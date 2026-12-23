package ru.macromind.demo;

import java.net.URI;
import java.time.Duration;
import java.util.Set;
import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "demo")
record DemoSettings(
        URI workerUrl,
        boolean live,
        String model,
        String origin,
        boolean secureCookie,
        boolean trustProxy,
        int concurrency,
        int queue,
        int sessions,
        int sessionMinutes,
        int timeoutSeconds,
        int startsPerMinute,
        int runsPerHour
) {
    DemoSettings {
        URI site = URI.create(origin);
        boolean local = loopback(site) && "http".equals(site.getScheme());
        if (!bareOrigin(site) || (!local && (!"https".equals(site.getScheme()) || !secureCookie))) {
            throw new IllegalArgumentException("Invalid DEMO_ORIGIN or DEMO_SECURE_COOKIE");
        }
        if (!bareOrigin(workerUrl) || !"http".equals(workerUrl.getScheme()) || workerUrl.getPort() < 1
                || !(loopback(workerUrl) || "worker".equals(workerUrl.getHost()))) {
            throw new IllegalArgumentException("Invalid DEMO_WORKER_URL");
        }
        if (!Set.of("qwen4", "qwen3.5:27b-q4_K_M").contains(model)) {
            throw new IllegalArgumentException("Invalid DEMO_MODEL");
        }
        if (concurrency < 1 || concurrency > 3 || queue < 0 || queue > 32
                || sessions < 1 || sessions > 2048 || sessionMinutes < 1 || sessionMinutes > 120
                || timeoutSeconds < 1 || timeoutSeconds > 1200
                || startsPerMinute < 1 || startsPerMinute > 100 || runsPerHour < 1 || runsPerHour > 100) {
            throw new IllegalArgumentException("Invalid demo limits");
        }
    }

    private static boolean bareOrigin(URI value) {
        return value.getHost() != null && value.getUserInfo() == null && value.getPath().isEmpty()
                && value.getQuery() == null && value.getFragment() == null && value.getPort() <= 65535;
    }

    private static boolean loopback(URI value) {
        return value.getHost() != null && Set.of("127.0.0.1", "localhost", "[::1]").contains(value.getHost());
    }

    Duration lifetime() {
        return Duration.ofMinutes(sessionMinutes);
    }

    String cookieName() {
        return secureCookie ? "__Host-mma-expert" : "mma-expert-local";
    }
}
