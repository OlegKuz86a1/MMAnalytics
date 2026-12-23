package ru.macromind.demo;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.UUID;
import java.util.zip.GZIPOutputStream;
import org.junit.jupiter.api.Test;

class AuditJournalTest {
    private final ObjectMapper json = new ObjectMapper().findAndRegisterModules();

    @Test
    void masksNetworksWithoutResolvingHostNames() {
        assertEquals("192.0.2.0/24", Trace.mask("192.0.2.123"));
        assertEquals("2001:db8:20:0:0:0:0:0/48", Trace.mask("2001:db8:20:65::12"));
        assertNull(Trace.mask("example.invalid"));
        assertNull(Trace.mask("127.0.0.1, 192.0.2.123"));
        assertNull(Trace.mask("127.1"));
        assertNull(Trace.mask(null));
    }

    @Test
    void runUsesTheSameRequestAndADistinctSessionId() {
        var request = UUID.randomUUID();
        var session = UUID.randomUUID();
        var original = new Trace(null, request, null, null);
        Trace.set(original.withSession(session).startRun());
        try {
            assertEquals(request, Trace.current().request());
            assertEquals(session, Trace.current().session());
            assertNotNull(Trace.current().run());
            assertNotEquals(session, Trace.current().run());
            assertNull(original.session());
        } finally {
            Trace.clear();
        }
        assertNull(Trace.current().session());
        assertNull(Trace.current().run());
    }

    private String pack(String data) throws IOException {
        var out = new ByteArrayOutputStream();
        try (var gzip = new GZIPOutputStream(out)) {
            gzip.write(data.getBytes(StandardCharsets.UTF_8));
        }
        return Base64.getUrlEncoder().encodeToString(out.toByteArray());
    }

    @Test
    void onlyAcceptsSmallStructuredTimings() throws IOException {
        String row = """
                [{"event_type":"model.call","operation":"v1.dossier","model":"qwen3.5:27b-q4_K_M",
                  "occurred_at":"2026-01-01T00:00:00Z","status":"success","duration_ms":42}]
                """;
        assertEquals(42, AuditJournal.decode(json, pack(row))[0].duration());
        assertThrows(IOException.class, () -> AuditJournal.decode(json, pack(row.replace("42", "-1"))));
        assertThrows(IOException.class, () -> AuditJournal.decode(json, pack(row.replace("v1.dossier", "/private/file"))));
        assertThrows(IOException.class, () -> AuditJournal.decode(json, pack(row.replace("model.call", "session.open"))));
        assertThrows(IOException.class, () -> AuditJournal.decode(json, pack(" ".repeat(65537))));
        assertThrows(IOException.class, () -> AuditJournal.decode(json, "a".repeat(8193)));
    }
}
