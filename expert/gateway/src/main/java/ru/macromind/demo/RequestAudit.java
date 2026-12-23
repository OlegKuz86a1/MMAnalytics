package ru.macromind.demo;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.time.Instant;
import java.util.Set;
import java.util.UUID;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

@Component
@Order(10)
@ConditionalOnProperty(name = "mma.workspace.enabled", havingValue = "false", matchIfMissing = true)
class RequestAudit extends OncePerRequestFilter {
    private final AuditJournal journal;
    private final DemoSettings settings;

    RequestAudit(AuditJournal journal, DemoSettings settings) {
        this.journal = journal;
        this.settings = settings;
    }

    static String address(DemoSettings settings, HttpServletRequest request) {
        String forwarded = request.getHeader("X-Real-IP");
        if (settings.trustProxy() && Trace.mask(forwarded) != null) {
            return forwarded;
        }
        return request.getRemoteAddr();
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        return !request.getRequestURI().startsWith("/api/demo/") && !"/".equals(request.getRequestURI());
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        var trace = new Trace(null, UUID.randomUUID(), null, Trace.mask(address(settings, req)));
        Trace.set(trace);
        res.setHeader("X-Request-ID", trace.request().toString());
        long start = System.nanoTime();
        Instant entered = Instant.now();
        boolean complete = false;
        try {
            chain.doFilter(req, res);
            complete = true;
        } finally {
            try {
                int code = complete ? res.getStatus() : 500;
                String status = code == 401 || code == 403 || code == 429 ? "denied" : code >= 400 ? "failure" : "success";
                String method = Set.of("POST","DELETE","GET","HEAD").contains(req.getMethod()) ? req.getMethod() : "OTHER";
                String uri = req.getRequestURI();
                String doc = uri.matches("/api/demo/documents/[1-4]") ? "D17-" + uri.charAt(uri.length()-1) : null;
                String route = doc != null ? "/api/demo/documents/{id}"
                        : Set.of("/", "/api/demo/session", "/api/demo/run", "/api/demo/example").contains(uri)
                        ? uri : "/api/demo/other";
                String operation = method + " " + route;
                String type = switch (operation) {
                    case "POST /api/demo/session" -> "session.open";
                    case "DELETE /api/demo/session" -> "session.close";
                    case "POST /api/demo/run" -> "report.submit";
                    case "GET /api/demo/documents/{id}" -> "document.read";
                    case "GET /api/demo/example" -> "report.example";
                    case "GET /" -> "site.visit";
                    default -> "http.request";
                };
                journal.event(Trace.current(), type, operation, status, code >= 400 ? "HTTP_" + code : null,
                        entered, AuditJournal.elapsed(start), null, doc, code);
            } finally {
                Trace.clear();
            }
        }
    }
}
