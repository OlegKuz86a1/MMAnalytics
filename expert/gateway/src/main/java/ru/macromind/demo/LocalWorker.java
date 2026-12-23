package ru.macromind.demo;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PreDestroy;
import java.io.IOException;
import java.net.ProxySelector;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import org.springframework.stereotype.Component;

@Component
class LocalWorker {
    private final HttpClient http = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(3))
            .followRedirects(HttpClient.Redirect.NEVER)
            .proxy(ProxySelector.of(null))
            .build();
    private final DemoSettings settings;
    private final ObjectMapper mapper;

    LocalWorker(DemoSettings settings, ObjectMapper mapper) {
        this.settings = settings;
        this.mapper = mapper;
    }

    private byte[] fetch(HttpRequest request) throws IOException, InterruptedException {
        var result = http.send(request, HttpResponse.BodyHandlers.ofByteArray());
        if (result.statusCode() != 200 || result.body().length > 131072) {
            throw new IOException("Worker response unavailable");
        }
        return result.body();
    }

    boolean ready() {
        var query = HttpRequest.newBuilder(settings.workerUrl().resolve("/health"))
                .timeout(Duration.ofSeconds(5)).GET().build();
        try {
            var health = mapper.readTree(fetch(query));
            return health.path("ready").asBoolean(false)
                    && settings.model().equals(health.path("model").asText());
        } catch (IOException e) {
            return false;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return false;
        }
    }

    AnalysisReport analyze() throws IOException, InterruptedException {
        var query = HttpRequest.newBuilder(settings.workerUrl().resolve("/analyze"))
                .timeout(Duration.ofSeconds(settings.timeoutSeconds()))
                .POST(HttpRequest.BodyPublishers.noBody()).build();
        var report = mapper.readValue(fetch(query), AnalysisReport.class);
        if (report == null || !settings.model().equals(report.model())) {
            throw new IOException("Unexpected model");
        }
        return report;
    }

    @PreDestroy
    void close() {
        http.shutdownNow();
    }
}
