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
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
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

    private static final class Guest {
        final Instant expiresAt;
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

    private View snapshot(Guest guest) {
        return guest == null ? new View(false, null, false, null, null, null)
                : new View(true, guest.expiresAt, settings.live(), settings.model(), guest.status, guest.report);
    }

    private Guest current(String token) {
        var guest = sessions.get(token);
        if (guest != null && !guest.expiresAt.isAfter(clock.instant())) {
            close(token);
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
        starts.charge(address, now);
        String id = UUID.randomUUID().toString();
        Guest opened = new Guest(now.plus(settings.lifetime()));
        sessions.put(id, opened);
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
        Runnable task = () -> process(token);
        try {
            executor.execute(task);
        } catch (RejectedExecutionException e) {
            throw new ResponseStatusException(TOO_MANY_REQUESTS, "Очередь заполнена. Повторите попытку позже.");
        }
        outstanding++;
        runs.charge(address, now);
        guest.status = "queued";
        guest.pending = task;
        return snapshot(guest);
    }

    synchronized boolean busy() {
        return outstanding > 0;
    }

    private void process(String token) {
        try {
            analyze(token);
        } finally {
            synchronized (this) {
                outstanding--;
            }
        }
    }

    private void analyze(String token) {
        synchronized (this) {
            Guest guest = current(token);
            if (guest == null) {
                return;
            }
            guest.pending = null;
            guest.status = "running";
        }
        AnalysisReport result = null;
        try {
            result = worker.analyze();
        } catch (IOException | RuntimeException e) {
            log.warn("Demo analysis failed: {}", e.getClass().getSimpleName());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        synchronized (this) {
            Guest guest = current(token);
            if (guest != null) {
                guest.report = result;
                guest.status = result == null ? "failed" : "done";
            }
        }
    }

    synchronized void close(String token) {
        Guest guest = sessions.remove(token);
        if (guest != null && guest.pending != null && executor.remove(guest.pending)) {
            outstanding--;
        }
    }

    @Scheduled(fixedDelay = 30000)
    synchronized void cleanup() {
        Instant now = clock.instant();
        sessions.entrySet().stream().filter(e -> !e.getValue().expiresAt.isAfter(now))
                .map(Map.Entry::getKey).toList().forEach(this::close);
        starts.expire(now);
        runs.expire(now);
    }

    @PreDestroy
    synchronized void stop() {
        sessions.clear();
        executor.shutdownNow();
    }
}
