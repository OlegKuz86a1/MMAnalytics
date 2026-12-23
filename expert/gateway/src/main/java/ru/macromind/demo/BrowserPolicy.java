package ru.macromind.demo;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Set;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

@Component
@ConditionalOnProperty(name = "mma.workspace.enabled", havingValue = "false", matchIfMissing = true)
class BrowserPolicy extends OncePerRequestFilter {
    private final DemoSettings settings;

    BrowserPolicy(DemoSettings settings) {
        this.settings = settings;
    }

    static void protect(HttpServletResponse response) {
        response.setHeader("Content-Security-Policy", "default-src 'self'; base-uri 'none'; form-action 'self'; "
                + "frame-ancestors 'self'; frame-src 'self' blob:; object-src 'none'; "
                + "img-src 'self' data:; style-src 'self' 'unsafe-inline'");
        response.setHeader("X-Content-Type-Options", "nosniff");
        response.setHeader("X-Frame-Options", "SAMEORIGIN");
        response.setHeader("Referrer-Policy", "no-referrer");
        response.setHeader("Cache-Control", "no-store");
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        protect(response);
        String method = request.getMethod();
        String origin = request.getHeader("Origin");
        String site = request.getHeader("Sec-Fetch-Site");
        boolean read = Set.of("GET", "HEAD").contains(method);
        boolean write = Set.of("POST", "DELETE").contains(method);
        if (!read && (!write || !"1".equals(request.getHeader("X-Demo"))
                || origin != null && !origin.equals(settings.origin())
                || site != null && !"same-origin".equals(site))) {
            response.setStatus(403);
            response.setContentType("application/json;charset=UTF-8");
            response.getWriter().write("{\"message\":\"Откройте демонстрацию на сайте MacroMind.\"}");
            return;
        }
        chain.doFilter(request, response);
    }
}
