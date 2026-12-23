package ru.macromind.demo;

import static org.springframework.http.HttpStatus.*;

import jakarta.annotation.PreDestroy;
import java.io.IOException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

@Service
class DemoSessions {
    record View(boolean active, Instant expiresAt, boolean liveEnabled,
                String model, String status, AnalysisReport report) {}
    record Opened(String token, View view, boolean created) {}

    private static final Logger log = LoggerFactory.getLogger(DemoSessions.class);
    private final Clock clock;
    private final DemoSettings settings;
    private final LocalWorker worker;
    private final ThreadPoolExecutor executor;
    private final Map<String, Guest> sessions = new HashMap<>();
    private final Quota starts;
    private final Quota runs;
    private int outstanding;
    private AuditJournal journal;
    private SessionCache cache;
    private ReportVault vault;

    private static final class Guest {
        final Instant expiresAt;
        UUID id = UUID.randomUUID();
        UUID run;
        Trace trace;
        Instant queued;
        long started;
        String status = "idle";
        AnalysisReport report;
        Runnable pending;

        Guest(Instant expiresAt) {
            this.expiresAt = expiresAt;
        }
    }

    private static final class Quota {
        private final Map<String, ArrayDeque<Instant>> timestamps = new HashMap<>();
        private final int limit;
        private final Duration period;

        Quota(int limit, Duration period) {
            this.limit = limit;
            this.period = period;
        }

        void expire(Instant now) {
            var before = now.minus(period);
            timestamps.values().removeIf(q -> {
                while (!q.isEmpty() && !q.peekFirst().isAfter(before)) {
                    q.removeFirst();
                }
                return q.isEmpty();
            });
        }

        void check(String address, Instant now) {
            expire(now);
            var prior = timestamps.get(address);
            if ((prior == null && timestamps.size() >= 4096) || (prior != null && prior.size() >= limit)) {
                throw new ResponseStatusException(TOO_MANY_REQUESTS, "Достигнут лимит запросов. Попробуйте позже.");
            }
        }

        void charge(String address, Instant now) {
            timestamps.computeIfAbsent(address, key -> new ArrayDeque<>()).addLast(now);
        }
    }

    DemoSessions(Clock clock, DemoSettings settings, LocalWorker worker) {
        this.clock = clock;
        this.settings = settings;
        this.worker = worker;
        this.starts = new Quota(settings.startsPerMinute(), Duration.ofMinutes(1));
        this.runs = new Quota(settings.runsPerHour(), Duration.ofHours(1));
        BlockingQueue<Runnable> queue = settings.queue() == 0
                ? new SynchronousQueue<>() : new ArrayBlockingQueue<>(settings.queue());
        this.executor = new ThreadPoolExecutor(settings.concurrency(), settings.concurrency(),
                0, TimeUnit.SECONDS, queue, Thread.ofPlatform().name("demo-analysis-", 1).factory());
    }

    @Autowired
    DemoSessions(Clock clock, DemoSettings settings, LocalWorker worker, AuditJournal journal,
                 ObjectProvider<SessionCache> cache, ObjectProvider<ReportVault> vault) {
        this(clock, settings, worker);
        this.journal = journal;
        this.cache = cache.getIfAvailable();
        this.vault = vault.getIfAvailable();
    }

    boolean storageReady() {
        return cache == null || cache.ready() && vault.ready();
    }

    private void save(String token, Guest guest) {
        if (cache != null) {
            cache.save(token, new SessionCache.State(guest.id, guest.expiresAt, guest.status, guest.run), clock.instant());
        }
    }

    private Guest restore(String token) {
        var state = cache.load(token);
        if (state == null || !state.expiresAt().isAfter(clock.instant())) {
            return null;
        }
        Guest guest = new Guest(state.expiresAt());
        guest.id = state.id();
        guest.run = state.runId();
        guest.status = state.status();
        if ("done".equals(guest.status)) {
            try {
                guest.report = vault.load(guest.id, guest.run);
            } catch (IOException e) {
                throw new ResponseStatusException(SERVICE_UNAVAILABLE, "Не удалось открыть сохранённый анализ.");
            }
        } else if (Set.of("running", "queued").contains(guest.status)) {
            guest.status = "failed";
            save(token, guest);
            var prior = new Trace(guest.id, Trace.current().request(), guest.run, null);
            journal.event(prior, "report.generate", "D17.verify", "failure", "PROCESS_RESTART",
                    clock.instant(), 0, settings.model(), null, null);
        }
        sessions.put(token, guest);
        return guest;
    }

    private void charge(String kind, String address, Duration period, int limit) {
        if (cache != null && !cache.charge(kind, address, period, limit)) {
            throw new ResponseStatusException(TOO_MANY_REQUESTS, "Достигнут лимит запросов. Попробуйте позже.");
        }
    }

    private View snapshot(Guest guest) {
        return guest == null ? new View(false, null, false, null, null, null)
                : new View(true, guest.expiresAt, settings.live(), settings.model(), guest.status, guest.report);
    }

    private Guest current(String token) {
        if (token == null || !token.matches("[0-9a-f-]{36}")) {
            return null;
        }
        var guest = sessions.get(token);
        if (guest == null && cache != null && sessions.size() < settings.sessions()) {
            guest = restore(token);
        }
        if (guest != null) {
            Trace.set(Trace.current().withSession(guest.id));
        }
        if (guest != null && !guest.expiresAt.isAfter(clock.instant())) {
            remove(token, "expired");
            return null;
        }
        return guest;
    }

    synchronized View view(String token) {
        return snapshot(current(token));
    }

    synchronized Opened open(String token, String address) {
        Guest guest = current(token);
        if (guest != null) {
            return new Opened(token, snapshot(guest), false);
        }
        Instant now = clock.instant();
        starts.check(address, now);
        if (sessions.size() >= settings.sessions()) {
            cleanup();
            if (sessions.size() >= settings.sessions()) {
                throw new ResponseStatusException(TOO_MANY_REQUESTS, "Нет свободных сессий. Попробуйте позже.");
            }
        }
        charge("open", address, Duration.ofMinutes(1), settings.startsPerMinute());
        starts.charge(address, now);
        String id = UUID.randomUUID().toString();
        Guest opened = new Guest(now.plus(settings.lifetime()));
        save(id, opened);
        sessions.put(id, opened);
        Trace.set(Trace.current().withSession(opened.id));
        return new Opened(id, snapshot(opened), true);
    }

    private Guest require(String token) {
        Guest guest = current(token);
        if (guest == null) {
            throw new ResponseStatusException(UNAUTHORIZED, "Откройте демонстрацию заново.");
        }
        return guest;
    }

    synchronized void authorize(String token) {
        require(token);
    }

    synchronized View submit(String token, String address) {
        Guest guest = require(token);
        if (!settings.live()) {
            throw new ResponseStatusException(SERVICE_UNAVAILABLE, "Доступен только учебный пример.");
        }
        if (!guest.status.equals("idle")) {
            throw new ResponseStatusException(CONFLICT, "В этой сессии проверка уже запускалась.");
        }
        Instant now = clock.instant();
        runs.check(address, now);
        if (executor.getActiveCount() >= settings.concurrency() && executor.getQueue().remainingCapacity() == 0) {
            throw new ResponseStatusException(TOO_MANY_REQUESTS, "Очередь заполнена. Повторите попытку позже.");
        }
        charge("run", address, Duration.ofHours(1), settings.runsPerHour());
        Trace trace = Trace.current().withSession(guest.id).startRun();
        Trace.set(trace);
        guest.trace = trace;
        guest.run = trace.run();
        guest.queued = clock.instant();
        guest.started = System.nanoTime();
        guest.status = "queued";
        guest.pending = () -> process(token, guest);
        try {
            save(token, guest);
            executor.execute(guest.pending);
        } catch (RuntimeException e) {
            guest.status = "idle";
            guest.pending = null;
            guest.run = null;
            if (e instanceof RejectedExecutionException) {
                save(token, guest);
                throw new ResponseStatusException(TOO_MANY_REQUESTS, "Очередь заполнена. Повторите попытку позже.");
            }
            throw e;
        }
        outstanding++;
        runs.charge(address, now);
        record(guest, "queued", null);
        return snapshot(guest);
    }

    synchronized boolean busy() {
        return outstanding > 0;
    }

    private void record(Guest guest, String status, String error) {
        if (journal != null) {
            journal.event(guest.trace, "report.generate", "D17.verify", status, error, guest.queued,
                    AuditJournal.elapsed(guest.started), settings.model(), null, null);
        }
    }

    private void process(String token, Guest guest) {
        Trace.set(guest.trace);
        try {
            synchronized (this) {
                if (current(token) != guest) {
                    record(guest, "cancelled", "SESSION_CLOSED");
                    return;
                }
                guest.pending = null;
                guest.status = "running";
                save(token, guest);
                record(guest, "started", null);
            }
            var analysis = worker.analyze();
            if (vault != null) {
                vault.save(guest.trace, analysis, guest.started);
            }
            synchronized (this) {
                if (sessions.get(token) == guest) {
                    guest.report = analysis;
                    guest.status = "done";
                    save(token, guest);
                }
            }
            record(guest, "success", null);
        } catch (InterruptedException e) {
            record(guest, "cancelled", "INTERRUPTED");
            synchronized (this) {
                if (sessions.get(token) == guest) {
                    markFailed(token, guest);
                }
            }
            Thread.currentThread().interrupt();
        } catch (IOException | RuntimeException e) {
            String error = e instanceof LocalWorker.WorkerError w ? "WORKER_HTTP_" + w.code
                    : e instanceof java.net.ConnectException ? "WORKER_UNAVAILABLE"
                    : e instanceof java.net.http.HttpTimeoutException ? "WORKER_TIMEOUT"
                    : "S3_WRITE_FAILURE".equals(e.getMessage()) ? "S3_WRITE_FAILURE"
                    : e instanceof IOException ? "WORKER_RESPONSE_FAILURE" : "STORAGE_FAILURE";
            log.warn("Demo analysis failed request={} code={}", guest.trace.request(), error);
            record(guest, "failure", error);
            synchronized (this) {
                if (sessions.get(token) == guest) {
                    markFailed(token, guest);
                }
            }
        } finally {
            Trace.clear();
            synchronized (this) {
                outstanding--;
            }
        }
    }

    private void markFailed(String token, Guest guest) {
        guest.status = "failed";
        guest.report = null;
        try {
            save(token, guest);
        } catch (RuntimeException unavailable) {
            log.error("session_write_failure request={}", guest.trace.request());
        }
    }

    synchronized void close(String token) {
        if (token == null || !token.matches("[0-9a-f-]{36}")) {
            return;
        }
        var existing = sessions.get(token);
        if (existing != null) {
            Trace.set(Trace.current().withSession(existing.id));
        } else if (cache != null) {
            var stored = cache.load(token);
            if (stored != null) {
                Trace.set(Trace.current().withSession(stored.id()));
            }
        }
        remove(token, "logout");
    }

    private void remove(String token, String reason) {
        Guest guest = sessions.remove(token);
        if (guest != null && guest.pending != null && executor.remove(guest.pending)) {
            outstanding--;
            record(guest, "cancelled", "SESSION_CLOSED");
        }
        if (guest != null && "expired".equals(reason) && journal != null) {
            journal.event(new Trace(guest.id, UUID.randomUUID(), null, null), "session.expire", reason,
                    "success", null, clock.instant(), 0, null, null, null);
        }
        if (cache != null) {
            cache.forget(token);
        }
    }

    @Scheduled(fixedDelay = 30000)
    synchronized void cleanup() {
        var now = clock.instant();
        sessions.entrySet().stream().filter(e -> !e.getValue().expiresAt.isAfter(now))
                .map(Map.Entry::getKey).toList().forEach(token -> remove(token, "expired"));
        starts.expire(now);
        runs.expire(now);
    }

    @PreDestroy
    synchronized void stop() {
        for (var entry : sessions.entrySet()) {
            Guest guest = entry.getValue();
            if (guest.pending != null && executor.remove(guest.pending)) {
                markFailed(entry.getKey(), guest);
                record(guest, "cancelled", "SHUTDOWN");
            }
        }
        sessions.clear();
        executor.shutdownNow();
    }
}
