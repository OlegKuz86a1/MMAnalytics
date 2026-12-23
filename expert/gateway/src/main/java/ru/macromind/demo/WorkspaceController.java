package ru.macromind.demo;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PreDestroy;
import jakarta.servlet.http.Cookie;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.io.InputStream;
import java.net.ProxySelector;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpHeaders;
import java.net.http.HttpRequest;
import java.net.http.HttpRequest.BodyPublishers;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.regex.Pattern;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@ConditionalOnProperty(name = "mma.workspace.enabled", havingValue = "true")
class WorkspaceController {
    private static final String COOKIE = "mma_workspace_audit";
    private static final Pattern SESSION = Pattern.compile("[a-f0-9]{32}\\.[0-9]{1,12}\\.[a-f0-9]{64}");
    private static final long MAX_BYTES = 64L * 1024 * 1024;
    private static final List<String> REQUEST_HEADERS = List.of("Accept", "Content-Type", "Range");
    private static final List<String> RESPONSE_HEADERS = List.of("Content-Type", "Content-Disposition",
            "Content-Length", "Content-Range", "Accept-Ranges", "Retry-After");
    private final HttpClient http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(3)).proxy(ProxySelector.of(null))
            .followRedirects(HttpClient.Redirect.NEVER).build();
    private final AtomicInteger active = new AtomicInteger();
    private final WorkspaceAccess access;
    private final DemoSettings settings;
    private final DemoSessions sessions;
    private final ObjectMapper mapper;

    WorkspaceController(WorkspaceAccess access, DemoSettings settings, DemoSessions sessions, ObjectMapper mapper) {
        this.access = access;
        this.settings = settings;
        this.sessions = sessions;
        this.mapper = mapper;
    }

    @GetMapping("/health")
    ResponseEntity<?> health() {
        int processing = -1;
        boolean ready = false;
        try {
            var request = HttpRequest.newBuilder(settings.workerUrl().resolve("/health"))
                    .timeout(Duration.ofSeconds(5)).GET().build();
            var response = http.send(request, HttpResponse.BodyHandlers.ofByteArray());
            if (response.statusCode() == 200 || response.statusCode() == 503) {
                var state = mapper.readTree(response.body());
                processing = state.path("active").asInt(-1);
                ready = response.statusCode() == 200 && state.path("ready").asBoolean(false)
                        && "processing".equals(state.path("service").asText())
                        && settings.model().equals(state.path("model").asText())
                        && processing >= 0 && sessions.storageReady();
            }
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
        } catch (IOException | RuntimeException ex) {
            ready = false;
        }
        int count = Math.max(processing, active.get());
        return ResponseEntity.status(ready ? 200 : 503)
                .body(Map.of("ready", ready, "workspace", true, "model", settings.model(),
                        "busy", processing < 0 || count > 0, "active", count));
    }

    private static void sendSession(HttpServletRequest request, HttpRequest.Builder worker) {
        if (request.getCookies() == null) {
            return;
        }
        for (Cookie cookie : request.getCookies()) {
            if (COOKIE.equals(cookie.getName()) && SESSION.matcher(cookie.getValue()).matches()) {
                worker.header("Cookie", COOKIE + "=" + cookie.getValue());
                return;
            }
        }
    }

    private void receiveSession(HttpHeaders headers, HttpServletResponse response) {
        for (String cookie : headers.allValues("Set-Cookie")) {
            String pair = cookie.split(";", 2)[0];
            if (pair.startsWith(COOKIE + "=")) {
                String value = pair.substring(COOKIE.length() + 1);
                if (SESSION.matcher(value).matches()) {
                    response.setHeader("Set-Cookie", ResponseCookie.from(COOKIE, value).httpOnly(true)
                            .secure(settings.secureCookie()).sameSite("Strict").path("/api").maxAge(1800).build().toString());
                    return;
                }
            }
        }
    }

    private HttpRequest prepare(HttpServletRequest request, Trace trace, long length) throws IOException {
        String query = request.getQueryString();
        URI uri = URI.create(settings.workerUrl().toString() + request.getRequestURI() + (query == null ? "" : "?" + query));
        if (uri.getRawFragment() != null || !uri.getRawAuthority().equals(settings.workerUrl().getRawAuthority())) {
            throw new IllegalArgumentException("Invalid URI");
        }
        var worker = HttpRequest.newBuilder(uri).timeout(Duration.ofSeconds(settings.timeoutSeconds()))
                .header("X-MMA-Workspace-Key", access.key()).header("X-MMA-Actor", access.actor())
                .header("X-Request-ID", trace.request().toString());
        if (trace.network() != null) {
            worker.header("X-MMA-Network", trace.network());
        }
        for (String header : REQUEST_HEADERS) {
            if (request.getHeader(header) != null) {
                worker.header(header, request.getHeader(header));
            }
        }
        sendSession(request, worker);
        var body = BodyPublishers.noBody();
        if (length > 0) {
            var source = new AtomicReference<InputStream>(request.getInputStream());
            body = BodyPublishers.fromPublisher(BodyPublishers.ofInputStream(() -> source.getAndSet(null)), length);
        }
        return worker.method(request.getMethod(), body).build();
    }

    @RequestMapping({"/api/v1/**", "/api/v2/**"})
    void proxy(HttpServletRequest request, HttpServletResponse response) throws IOException {
        var trace = (Trace) request.getAttribute(WorkspaceAccess.TRACE);
        long length = request.getContentLengthLong();
        boolean read = "GET".equals(request.getMethod()) || "HEAD".equals(request.getMethod());
        if (trace == null || !request.getRequestURI().startsWith("/api/")) {
            response.setStatus(403);
        } else if (length > MAX_BYTES) {
            response.setStatus(413);
        } else if (request.getHeader("Transfer-Encoding") != null || length < 0 && request.getContentType() != null) {
            response.setStatus(411);
        } else if (read && length > 0 || request.getHeader("Content-Encoding") != null) {
            response.setStatus(400);
        } else {
            active.incrementAndGet();
            try {
                forward(prepare(request, trace, length), response);
            } catch (IllegalArgumentException ex) {
                response.setStatus(400);
            } catch (HttpTimeoutException ex) {
                response.setStatus(504);
            } catch (InterruptedException ex) {
                Thread.currentThread().interrupt();
                response.setStatus(503);
            } catch (IOException ex) {
                if (response.isCommitted()) {
                    throw ex;
                }
                response.resetBuffer();
                response.setHeader("Content-Length", "0");
                response.setStatus(502);
            } finally {
                active.decrementAndGet();
            }
        }
    }

    private void forward(HttpRequest request, HttpServletResponse response) throws IOException, InterruptedException {
        var worker = http.send(request, HttpResponse.BodyHandlers.ofInputStream());
        try (InputStream input = worker.body()) {
            int code = worker.statusCode();
            if (code >= 300 && code < 400 || code == 401 || code >= 500) {
                response.setStatus(code == 503 || code == 504 ? code : 502);
                return;
            }
            response.setStatus(code);
            receiveSession(worker.headers(), response);
            for (String header : RESPONSE_HEADERS) {
                worker.headers().firstValue(header).ifPresent(value -> response.setHeader(header, value));
            }
            if (!"HEAD".equals(request.method())) {
                input.transferTo(response.getOutputStream());
            }
        }
    }

    @PreDestroy
    void close() {
        http.shutdownNow();
    }
}
