package ru.macromind.demo;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.Base64;
import java.util.Set;
import java.util.UUID;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.annotation.Order;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

@Component
@Order(0)
@ConditionalOnProperty(name = "mma.workspace.enabled", havingValue = "true")
class WorkspaceAccess extends OncePerRequestFilter {
    static final String TRACE = WorkspaceAccess.class.getName() + ".trace";
    private final DemoSettings settings;
    private final AuditJournal journal;
    private final String host;
    private final String actor;
    private final byte[] credentials;
    private final String key;

    WorkspaceAccess(DemoSettings settings, AuditJournal journal, Environment environment) throws IOException {
        this.settings = settings;
        this.journal = journal;
        this.host = URI.create(settings.origin()).getRawAuthority();
        this.actor = environment.getRequiredProperty("MMA_WORKSPACE_USER");
        if (!actor.matches("[a-zA-Z0-9._@-]{1,128}")) {
            throw new IllegalStateException("Invalid MMA_WORKSPACE_USER");
        }
        String password = readSecret(environment, "MMA_WORKSPACE_PASSWORD_FILE", 20);
        this.key = readSecret(environment, "MMA_WORKSPACE_KEY_FILE", 32);
        if (password.equals(key)) {
            throw new IllegalStateException("Workspace credentials must be distinct");
        }
        this.credentials = (actor + ":" + password).getBytes(StandardCharsets.US_ASCII);
    }

    private static String readSecret(Environment environment, String name, int min) throws IOException {
        Path path = Path.of(environment.getRequiredProperty(name));
        if (!path.isAbsolute() || !Files.isRegularFile(path) || Files.size(path) > 258) {
            throw new IllegalStateException("Invalid " + name);
        }
        String value = Files.readString(path).replaceFirst("\\r?\\n\\z", "");
        if (value.length() < min || !value.matches("[!-~]{1,256}")) {
            throw new IllegalStateException("Invalid " + name);
        }
        return value;
    }

    String actor() {
        return actor;
    }

    String key() {
        return key;
    }

    private static String single(HttpServletRequest request, String name) {
        var values = request.getHeaders(name);
        if (!values.hasMoreElements()) {
            return null;
        }
        String value = values.nextElement();
        return values.hasMoreElements() ? "" : value;
    }

    private boolean authorized(HttpServletRequest request) {
        String value = single(request, "Authorization");
        if (value == null || value.length() > 526 || !value.regionMatches(true, 0, "Basic ", 0, 6)) {
            return false;
        }
        try {
            return MessageDigest.isEqual(credentials, Base64.getDecoder().decode(value.substring(6)));
        } catch (IllegalArgumentException ex) {
            return false;
        }
    }

    private boolean sameOrigin(HttpServletRequest request, boolean read) {
        String origin = single(request, "Origin");
        String site = single(request, "Sec-Fetch-Site");
        return host.equalsIgnoreCase(single(request, "Host"))
                && (read && origin == null || settings.origin().equalsIgnoreCase(origin))
                && (site == null || "same-origin".equals(site) || read && "none".equals(site));
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        BrowserPolicy.protect(response);
        response.setHeader("Referrer-Policy", "same-origin");
        String method = request.getMethod();
        String path = request.getRequestURI();
        boolean read = "GET".equals(method) || "HEAD".equals(method);
        if (read && "/health".equals(path)) {
            chain.doFilter(request, response);
            return;
        }
        long start = System.nanoTime();
        Instant entered = Instant.now();
        var trace = new Trace(null, UUID.randomUUID(), null, Trace.mask(RequestAudit.address(settings, request)));
        request.setAttribute(TRACE, trace);
        response.setHeader("X-Request-ID", trace.request().toString());
        boolean api = path.startsWith("/api/");
        boolean permitted = sameOrigin(request, read) && (read || Set.of("POST", "PUT", "PATCH", "DELETE").contains(method));
        boolean authenticated = permitted && authorized(request);
        boolean complete = false;
        try {
            if (!permitted) {
                response.setStatus(403);
            } else if (!authenticated) {
                response.setHeader("WWW-Authenticate", "Basic realm=\"MacroMind\", charset=\"UTF-8\"");
                response.setStatus(401);
            } else if ((api && !path.matches("/api/v[12]/[A-Za-z0-9_./-]+")) || path.contains("..")
                    || path.contains("//") || (!read && !api)) {
                response.setStatus(404);
            } else {
                chain.doFilter(request, response);
            }
            complete = true;
        } finally {
            if (api || "/".equals(path) || response.getStatus() >= 400 || !complete) {
                journal.workspace(trace, api ? "workspace.api" : "workspace.ui", authenticated,
                        complete ? response.getStatus() : 500, entered, AuditJournal.elapsed(start));
            }
        }
    }
}
