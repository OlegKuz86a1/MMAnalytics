package ru.macromind.demo;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;

@EnabledIfEnvironmentVariable(named = "MMA_AUDIT_INTEGRATION", matches = "true")
@SpringBootTest(properties = {
        "demo.live=false", "demo.origin=https://demo.example.invalid", "demo.secure-cookie=true",
        "demo.starts-per-minute=60", "demo.trust-proxy=false"
})
@AutoConfigureMockMvc
class PersistenceTest {
    @Autowired MockMvc http;
    @Autowired JdbcTemplate db;

    @Test
    void guestCanReadOneDocumentAndRevokeAccessWithoutLeakingTheCookie() throws Exception {
        String path = "/api/demo/session";
        var response = http.perform(post(path).header("X-Demo", "1").header("X-Real-IP", "192.0.2.123"))
                .andExpect(status().isOk()).andReturn().getResponse();
        var cookie = response.getCookie("__Host-mma-expert");
        assertNotNull(cookie);
        var request = UUID.fromString(response.getHeader("X-Request-ID"));
        var session = db.queryForObject("""
                SELECT session_id FROM audit_events WHERE request_id=? AND event_type='session.open'
                AND NOT authenticated AND actor_id IS NULL AND source_ip='127.0.0.0/24'::inet
                """, UUID.class, request);
        assertNotNull(session);
        assertNotEquals(session.toString(), cookie.getValue());
        http.perform(get("/api/demo/documents/1").cookie(cookie))
                .andExpect(status().isOk()).andExpect(content().contentType("application/pdf"));
        http.perform(delete(path).header("X-Demo", "1").cookie(cookie)).andExpect(status().isNoContent());
        http.perform(get("/api/demo/documents/1").cookie(cookie)).andExpect(status().isUnauthorized());
        assertEquals(1, db.queryForObject("""
                SELECT count(*) FROM audit_events WHERE session_id=? AND document_id='D17-1'
                AND event_type='document.read' AND status='success' AND document_type='pdf'
                AND document_size>0 AND length(document_sha256)=64
                """, Integer.class, session));
        assertEquals(0, db.queryForObject("""
                SELECT count(*) FROM audit_events a WHERE session_id=? AND strpos(row_to_json(a)::text,?) > 0
                """, Integer.class, session, cookie.getValue()));
    }
}
