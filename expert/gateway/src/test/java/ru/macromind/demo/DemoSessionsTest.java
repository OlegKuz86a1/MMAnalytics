package ru.macromind.demo;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.URI;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;
import org.springframework.web.server.ResponseStatusException;

class DemoSessionsTest {
    private static DemoSettings settings(String worker, String site, boolean secure) {
        return new DemoSettings(URI.create(worker), true, "qwen4", site, secure, false,
                1, 1, 16, 30, 210, 4, 2);
    }

    private static final DemoSettings CONFIG = settings("http://worker:8000", "https://demo.test", true);

    static class TestClock extends Clock {
        private Instant now = Instant.parse("2026-01-01T10:00:00Z");
        public Instant instant() { return now; }
        public ZoneId getZone() { return ZoneOffset.UTC; }
        public Clock withZone(ZoneId zone) { return Clock.fixed(now, zone); }
        void advance(long minutes) { now = now.plus(Duration.ofMinutes(minutes)); }
    }

    static class TestWorker extends LocalWorker {
        final CountDownLatch started = new CountDownLatch(1);
        final CountDownLatch release = new CountDownLatch(1);
        final AtomicInteger calls = new AtomicInteger();

        TestWorker() {
            super(CONFIG, new ObjectMapper());
        }

        @Override
        AnalysisReport analyze() throws IOException, InterruptedException {
            calls.incrementAndGet();
            started.countDown();
            if (!release.await(5, TimeUnit.SECONDS)) {
                throw new IOException("Timeout");
            }
            try (var stream = new ClassPathResource("demo/example.json").getInputStream()) {
                var demo = new ObjectMapper().readValue(stream, AnalysisReport.class);
                return new AnalysisReport(demo.versions(), CONFIG.model());
            }
        }
    }

    final TestClock clock = new TestClock();
    final TestWorker worker = new TestWorker();
    final DemoSessions sessions = new DemoSessions(clock, CONFIG, worker);

    @AfterEach
    void shutdown() {
        sessions.stop();
        worker.close();
    }

    private static void rejected(int status, Runnable op) {
        var error = assertThrows(ResponseStatusException.class, op::run);
        assertEquals(status, error.getStatusCode().value());
    }

    private DemoSessions.View awaitDone(String token) throws InterruptedException {
        for (int i = 0; i < 300; i++) {
            var view = sessions.view(token);
            if ("done".equals(view.status())) {
                return view;
            }
            Thread.sleep(10);
        }
        throw new AssertionError("Missing report");
    }

    @Test
    void reportsBelongToTheirSessionsAndCannotBeRunTwice() throws InterruptedException {
        String one = sessions.open(null, "a").token();
        String two = sessions.open(null, "b").token();
        sessions.submit(one, "a");
        assertTrue(worker.started.await(2, TimeUnit.SECONDS));
        assertEquals("running", sessions.view(one).status());
        rejected(409, () -> sessions.submit(one, "a"));
        worker.release.countDown();
        assertNotNull(awaitDone(one).report());
        assertNull(sessions.view(two).report());
        assertEquals("idle", sessions.view(two).status());
        rejected(409, () -> sessions.submit(one, "a"));
        assertEquals(1, worker.calls.get());
    }

    @Test
    void boundedQueueRejectsExcessAndRevokedGuestDoesNotStart() throws InterruptedException {
        String one = sessions.open(null, "a").token();
        String two = sessions.open(null, "b").token();
        String three = sessions.open(null, "c").token();
        sessions.submit(one, "a");
        assertTrue(worker.started.await(2, TimeUnit.SECONDS));
        assertEquals("queued", sessions.submit(two, "b").status());
        rejected(429, () -> sessions.submit(three, "c"));
        assertEquals("idle", sessions.view(three).status());
        sessions.close(two);
        sessions.close(one);
        sessions.submit(three, "c");
        worker.release.countDown();
        assertNotNull(awaitDone(three).report());
        assertFalse(sessions.view(two).active());
        assertFalse(sessions.view(one).active());
        assertEquals(2, worker.calls.get());
    }

    @Test
    void workerStaysBusyUntilRunningJobEndsEvenAfterLogout() throws InterruptedException {
        String one = sessions.open(null, "a").token();
        String two = sessions.open(null, "b").token();
        assertFalse(sessions.busy());
        sessions.submit(one, "a");
        assertTrue(sessions.busy());
        assertTrue(worker.started.await(2, TimeUnit.SECONDS));
        sessions.submit(two, "b");
        sessions.close(one);
        sessions.close(two);
        assertTrue(sessions.busy());
        worker.release.countDown();
        for (int i = 0; i < 300 && sessions.busy(); i++) {
            Thread.sleep(10);
        }
        assertFalse(sessions.busy());
        assertEquals(1, worker.calls.get());
    }

    @Test
    void sessionsCannotBeRenewedByPolling() {
        var first = sessions.open(null, "a");
        clock.advance(29);
        var again = sessions.open(first.token(), "a");
        assertFalse(again.created());
        assertEquals(first.view().expiresAt(), again.view().expiresAt());
        clock.advance(1);
        assertFalse(sessions.view(first.token()).active());
        rejected(401, () -> sessions.submit(first.token(), "a"));
        assertNotEquals(first.token(), sessions.open(first.token(), "a").token());
    }

    @Test
    void sessionAndRunBudgetsSurviveLogout() throws InterruptedException {
        worker.release.countDown();
        for (int i = 0; i < 2; i++) {
            var token = sessions.open(null, "a").token();
            sessions.submit(token, "a");
            awaitDone(token);
            sessions.close(token);
        }
        String third = sessions.open(null, "a").token();
        rejected(429, () -> sessions.submit(third, "a"));
        sessions.open(null, "a");
        rejected(429, () -> sessions.open(null, "a"));
        clock.advance(1);
        sessions.open(null, "a");
        clock.advance(59);
        sessions.cleanup();
        assertFalse(sessions.view(third).active());
        String next = sessions.open(null, "a").token();
        assertEquals("queued", sessions.submit(next, "a").status());
    }

    @Test
    void allowOnlyInternalWorkersAndSecurePublicCookies() {
        assertThrows(IllegalArgumentException.class, () -> settings("https://elsewhere.test", "https://demo.test", true));
        assertThrows(IllegalArgumentException.class, () -> settings("http://worker:8000", "https://demo.test", false));
        assertThrows(IllegalArgumentException.class, () -> settings("http://worker:8000", "http://demo.test", true));
        assertDoesNotThrow(() -> settings("http://127.0.0.1:8000", "http://localhost:8080", false));
    }

    @Test
    void firstVersionCannotReferenceFutureStatement() throws Exception {
        try (var stream = new ClassPathResource("demo/example.json").getInputStream()) {
            var demo = new ObjectMapper().readValue(stream, AnalysisReport.class);
            var first = new AnalysisReport.Version(1, demo.versions().get(1).items(), "");
            assertThrows(IllegalArgumentException.class,
                    () -> new AnalysisReport(List.of(first, demo.versions().get(1)), "qwen4"));
        }
    }
}
