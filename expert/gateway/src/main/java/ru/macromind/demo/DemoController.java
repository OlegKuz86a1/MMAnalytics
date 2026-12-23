package ru.macromind.demo;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.Cookie;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.time.Duration;
import java.util.Map;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.io.Resource;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@ConditionalOnProperty(name = "mma.workspace.enabled", havingValue = "false", matchIfMissing = true)
class DemoController {
    private final DemoSettings settings;
    private final DemoSessions sessions;
    private final LocalWorker worker;
    private final AnalysisReport example;
    private final ReportVault vault;

    DemoController(DemoSettings settings, DemoSessions sessions, LocalWorker worker, ObjectMapper mapper, ObjectProvider<ReportVault> vault)
            throws IOException {
        this.settings = settings;
        this.sessions = sessions;
        this.worker = worker;
        this.vault = vault.getIfAvailable();
        try (var stream = new ClassPathResource("demo/example.json").getInputStream()) {
            this.example = mapper.readValue(stream, AnalysisReport.class);
        }
    }

    private String token(HttpServletRequest request) {
        if (request.getCookies() != null) {
            for (Cookie cookie : request.getCookies()) {
                if (cookie.getName().equals(settings.cookieName())) {
                    return cookie.getValue();
                }
            }
        }
        return null;
    }

    private String sessionCookie(String id, Duration ttl) {
        return ResponseCookie.from(settings.cookieName(), id).httpOnly(true).secure(settings.secureCookie())
                .sameSite("Strict").path("/").maxAge(ttl).build().toString();
    }

    @GetMapping("/health")
    ResponseEntity<?> health() {
        boolean ready;
        try {
            ready = sessions.storageReady() && (!settings.live() || worker.ready());
        } catch (RuntimeException e) {
            ready = false;
        }
        return ResponseEntity.status(ready ? 200 : 503)
                .body(Map.of("ready", ready, "liveEnabled", settings.live(),
                        "model", settings.model(), "busy", sessions.busy()));
    }

    @GetMapping("/api/demo/session")
    DemoSessions.View session(HttpServletRequest request) {
        return sessions.view(token(request));
    }

    @PostMapping("/api/demo/session")
    ResponseEntity<DemoSessions.View> open(HttpServletRequest request) {
        var opened = sessions.open(token(request), RequestAudit.address(settings, request));
        var response = ResponseEntity.ok();
        if (opened.created()) {
            response.header(HttpHeaders.SET_COOKIE, sessionCookie(opened.token(), settings.lifetime()));
        }
        return response.body(opened.view());
    }

    @DeleteMapping("/api/demo/session")
    ResponseEntity<Void> close(HttpServletRequest request) {
        sessions.close(token(request));
        return ResponseEntity.noContent()
                .header(HttpHeaders.SET_COOKIE, sessionCookie("", Duration.ZERO)).build();
    }

    @PostMapping("/api/demo/run")
    ResponseEntity<DemoSessions.View> run(HttpServletRequest request) {
        return ResponseEntity.accepted().body(sessions.submit(token(request), RequestAudit.address(settings, request)));
    }

    @GetMapping("/api/demo/example")
    AnalysisReport example(HttpServletRequest request) {
        sessions.authorize(token(request));
        return example;
    }

    @GetMapping("/api/demo/documents/{id:[1-4]}")
    ResponseEntity<Resource> document(@PathVariable String id, HttpServletRequest request) throws IOException {
        sessions.authorize(token(request));
        return ResponseEntity.ok().contentType(MediaType.APPLICATION_PDF)
                .header(HttpHeaders.CONTENT_DISPOSITION, "inline; filename=\"D17-" + id + ".pdf\"")
                .body(vault == null ? new ClassPathResource("demo/" + id + ".pdf")
                        : new ByteArrayResource(vault.document(id)));
    }

    @ExceptionHandler({IOException.class, org.springframework.dao.DataAccessException.class})
    ResponseEntity<?> unavailable() {
        return ResponseEntity.status(503).body(Map.of("message", "Хранилище временно недоступно."));
    }

    @ExceptionHandler(ResponseStatusException.class)
    ResponseEntity<?> error(ResponseStatusException ex) {
        return ResponseEntity.status(ex.getStatusCode()).body(Map.of("message", ex.getReason()));
    }
}
