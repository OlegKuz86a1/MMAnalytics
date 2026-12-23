package ru.macromind.demo;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.hamcrest.Matchers.containsString;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import io.minio.MinioClient;
import jakarta.servlet.http.Cookie;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

@SpringBootTest(properties = {
        "mma.workspace.enabled=true", "demo.origin=https://workspace.example.invalid:8443",
        "demo.secure-cookie=true", "demo.model=qwen4", "demo.trust-proxy=false"
})
@AutoConfigureMockMvc
class WorkspaceGatewayTest {
    private static final String HOST = "workspace.example.invalid:8443";
    private static final String ORIGIN = "https://" + HOST;
    private static final String PROJECTS = "/api/v1/pitchdeck/projects";
    private static final String ACTOR = "operator";
    private static final String PASSWORD = UUID.randomUUID().toString();
    private static final String KEY = UUID.randomUUID().toString();
    private static final String BASIC = "Basic " + Base64.getEncoder().encodeToString((ACTOR + ":" + PASSWORD).getBytes(UTF_8));
    private static final String SESSION = "a".repeat(32) + ".1700000000." + "b".repeat(64);
    private static final byte[] DOCUMENT = {0, 7, 42, -1, 13, 10, 0};
    private static final AtomicReference<Call> last = new AtomicReference<>();
    private static HttpServer worker;
    @TempDir
    static Path secrets;
    @Autowired
    MockMvc http;
    @Autowired
    DemoSettings settings;
    @Autowired
    AuditJournal journal;

    record Call(String path, Headers headers, byte[] body) {}

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) throws IOException {
        var password = Files.writeString(secrets.resolve("password"), PASSWORD + "\n");
        var key = Files.writeString(secrets.resolve("key"), KEY);
        worker = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        worker.createContext("/", WorkspaceGatewayTest::respond);
        worker.start();
        registry.add("demo.worker-url", () -> "http://127.0.0.1:" + worker.getAddress().getPort());
        registry.add("MMA_WORKSPACE_USER", () -> ACTOR);
        registry.add("MMA_WORKSPACE_PASSWORD_FILE", password::toString);
        registry.add("MMA_WORKSPACE_KEY_FILE", key::toString);
    }

    private static void respond(HttpExchange exchange) throws IOException {
        try (exchange) {
            String path = exchange.getRequestURI().toASCIIString();
            last.set(new Call(path, exchange.getRequestHeaders(), exchange.getRequestBody().readAllBytes()));
            byte[] data = "{\"id\":1}".getBytes(UTF_8);
            int code = 200;
            var headers = exchange.getResponseHeaders();
            headers.set("Content-Type", "application/json");
            if (path.equals("/workspace") || path.equals("/workspace/")) {
                exchange.sendResponseHeaders("HEAD".equals(exchange.getRequestMethod()) ? 200 : 405, -1);
                return;
            }
            if (path.equals("/health")) {
                data = "{\"ready\":true,\"service\":\"processing\",\"model\":\"qwen4\",\"active\":2}".getBytes(UTF_8);
            } else if (path.endsWith("/download")) {
                headers.set("Content-Type", "application/octet-stream");
                headers.set("Content-Disposition", "attachment; filename=example.docx");
                data = DOCUMENT;
            } else if (path.endsWith("/redirect")) {
                headers.set("Location", "http://127.0.0.1:" + worker.getAddress().getPort() + "/outside");
                code = 307;
            } else {
                headers.add("Set-Cookie", "untrusted=value");
                headers.add("Set-Cookie", "mma_workspace_audit=" + SESSION + "; Path=/api; HttpOnly");
                headers.set("X-MMA-Workspace-Key", KEY);
            }
            exchange.sendResponseHeaders(code, data.length);
            exchange.getResponseBody().write(data);
        }
    }

    @AfterAll
    static void stop() {
        if (worker != null) {
            worker.stop(0);
        }
    }

    @BeforeEach
    void reset() {
        last.set(null);
    }

    private MockHttpServletRequestBuilder login(MockHttpServletRequestBuilder request) {
        return request.header("Host", HOST).header("Authorization", BASIC);
    }

    @Test
    void protectsPrivateAssetsAndRejectsGuestSessions() throws Exception {
        for (String path : new String[]{"/", "/index.html", "/assets/workspace-probe.js", PROJECTS}) {
            http.perform(get(path).header("Host", HOST).cookie(new Cookie("__Host-mma-expert", "guest")))
                    .andExpect(status().isUnauthorized()).andExpect(header().string("WWW-Authenticate", containsString("Basic")));
        }
        http.perform(get(PROJECTS).header("Host", HOST).header("Authorization", "Basic malformed!"))
                .andExpect(status().isUnauthorized());
        http.perform(login(get("/index.html"))).andExpect(status().isOk())
                .andExpect(content().string(containsString("Workspace probe")));
        http.perform(login(get("/assets/workspace-probe.js"))).andExpect(status().isOk())
                .andExpect(header().string("Cache-Control", "no-store"));
        http.perform(login(get("/api/demo/session"))).andExpect(status().isNotFound());
        http.perform(login(post("/api/demo/run")).header("X-Demo", "1").header("Origin", ORIGIN))
                .andExpect(status().isNotFound());
        assertNull(last.get());
    }

    @Test
    void deniesWrongHostCrossOriginAndUnsupportedRequests() throws Exception {
        http.perform(get(PROJECTS).header("Host", "elsewhere.invalid").header("Authorization", BASIC))
                .andExpect(status().isForbidden());
        http.perform(login(get(PROJECTS)).header("Origin", "https://elsewhere.invalid")).andExpect(status().isForbidden());
        http.perform(login(post(PROJECTS))).andExpect(status().isForbidden());
        http.perform(login(put(PROJECTS)).header("Origin", ORIGIN).header("Sec-Fetch-Site", "same-site"))
                .andExpect(status().isForbidden());
        http.perform(login(delete(PROJECTS)).header("Origin", "null")).andExpect(status().isForbidden());
        http.perform(login(options(PROJECTS)).header("Origin", ORIGIN)).andExpect(status().isForbidden());
        http.perform(login(get("/api/v1/a/../demo/session"))).andExpect(status().isNotFound());
        http.perform(login(post(PROJECTS)).header("Origin", ORIGIN).header("Transfer-Encoding", "chunked"))
                .andExpect(status().isLengthRequired());
        http.perform(context -> {
            var request = new org.springframework.mock.web.MockHttpServletRequest(context, "POST", PROJECTS) {
                @Override
                public long getContentLengthLong() {
                    return 64L * 1024 * 1024 + 1;
                }
            };
            request.addHeader("Origin", ORIGIN);
            request.addHeader("Host", HOST);
            request.addHeader("Authorization", BASIC);
            return request;
        }).andExpect(status().isPayloadTooLarge());
        assertNull(last.get());
    }

    @Test
    void streamsMultipartWithTrustedIdentityAndOnlyAuditCookie() throws Exception {
        String type = "multipart/form-data; boundary=example";
        String multipart = "--example\r\nContent-Disposition: form-data; name=\"files\"; filename=\"file.pdf\"\r\n"
                + "Content-Type: application/pdf\r\n\r\n%PDF-1.7\r\n" + "A".repeat(150000) + "\r\n--example--\r\n";
        var response = http.perform(login(post(PROJECTS + "?revision=4")).header("Origin", ORIGIN)
                        .header("Sec-Fetch-Site", "same-origin").header("X-MMA-Actor", "spoof")
                        .header("X-MMA-Workspace-Key", "spoof").header("X-MMA-Network", "spoof")
                        .header("X-Request-ID", "spoof").header("X-Real-IP", "192.0.2.9")
                        .header("X-Forwarded-For", "192.0.2.9").cookie(new Cookie("private", "ignore"),
                                new Cookie("mma_workspace_audit", SESSION))
                        .contentType(type).content(multipart.getBytes(UTF_8)))
                .andExpect(status().isOk()).andExpect(jsonPath("$.id").value(1))
                .andExpect(header().doesNotExist("X-MMA-Workspace-Key"))
                .andExpect(cookie().value("mma_workspace_audit", SESSION)).andExpect(cookie().doesNotExist("untrusted"))
                .andExpect(cookie().httpOnly("mma_workspace_audit", true)).andExpect(cookie().secure("mma_workspace_audit", true))
                .andReturn().getResponse();
        var call = last.get();
        var headers = call.headers();
        assertEquals(PROJECTS + "?revision=4", call.path());
        assertArrayEquals(multipart.getBytes(UTF_8), call.body());
        assertTrue(headers.getFirst("Content-Type").startsWith(type));
        assertEquals("mma_workspace_audit=" + SESSION, headers.getFirst("Cookie"));
        assertEquals(ACTOR, headers.getFirst("X-MMA-Actor"));
        assertEquals(KEY, headers.getFirst("X-MMA-Workspace-Key"));
        assertEquals("127.0.0.0/24", headers.getFirst("X-MMA-Network"));
        assertEquals(UUID.fromString(response.getHeader("X-Request-ID")).toString(), headers.getFirst("X-Request-ID"));
        for (String field : new String[]{"Authorization", "Origin", "X-Real-IP", "X-Forwarded-For"}) {
            assertNull(headers.getFirst(field));
        }
    }

    @Test
    void servesBinaryDownloadsAndResearchWithoutFollowingRedirects() throws Exception {
        http.perform(login(get(PROJECTS + "/download"))).andExpect(status().isOk())
                .andExpect(header().string("Content-Disposition", "attachment; filename=example.docx"))
                .andExpect(content().bytes(DOCUMENT));
        http.perform(login(get("/api/v2/research"))).andExpect(status().isOk());
        assertEquals("/api/v2/research", last.get().path());
        http.perform(login(get(PROJECTS + "/redirect"))).andExpect(status().isBadGateway())
                .andExpect(header().doesNotExist("Location"));
        assertEquals(PROJECTS + "/redirect", last.get().path());
    }

    @Test
    void healthShowsWorkerActivityWithoutSecrets() throws Exception {
        http.perform(get("/health")).andExpect(status().isOk())
                .andExpect(jsonPath("$.ready").value(true)).andExpect(jsonPath("$.busy").value(true))
                .andExpect(jsonPath("$.active").value(2));
        assertNull(last.get().headers().getFirst("X-MMA-Workspace-Key"));
        assertNull(last.get().headers().getFirst("X-MMA-Actor"));
    }

    @Test
    void workspaceChecksStorageWithoutSeedingDemoDocuments() throws Exception {
        var env = new MockEnvironment().withProperty("MMA_S3_BUCKET", "workspace").withProperty("mma.workspace.enabled", "true");
        var storage = MinioClient.builder().endpoint(settings.workerUrl().toString()).region("us-east-1").build();
        var db = new JdbcTemplate() {
            @Override
            public <T> T queryForObject(String sql, Class<T> type) {
                assertEquals("SELECT 1", sql);
                return type.cast(1);
            }
        };
        var vault = new ReportVault(null, db, null, storage, null, env);
        vault.run(null);
        assertTrue(vault.ready());
        assertThrows(IOException.class, () -> vault.document("1"));
        assertTrue(last.get().path().startsWith("/workspace"));
    }

    @Test
    void rejectsMissingWeakAndReusedSecrets(@TempDir Path temp) throws Exception {
        var env = new MockEnvironment().withProperty("MMA_WORKSPACE_USER", ACTOR);
        assertThrows(IllegalStateException.class, () -> new WorkspaceAccess(settings, journal, env));
        var file = Files.writeString(temp.resolve("password"), "short");
        env.setProperty("MMA_WORKSPACE_PASSWORD_FILE", file.toString());
        env.setProperty("MMA_WORKSPACE_KEY_FILE", file.toString());
        assertThrows(IllegalStateException.class, () -> new WorkspaceAccess(settings, journal, env));
        Files.writeString(file, PASSWORD);
        assertThrows(IllegalStateException.class, () -> new WorkspaceAccess(settings, journal, env));
    }
}
