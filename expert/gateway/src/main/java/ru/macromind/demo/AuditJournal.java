package ru.macromind.demo;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.net.http.HttpHeaders;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.Base64;
import java.util.Set;
import java.util.UUID;
import java.util.zip.GZIPInputStream;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

@Component
class AuditJournal {
    private static final Logger log = LoggerFactory.getLogger(AuditJournal.class);
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private final ObjectProvider<TransactionTemplate> transactions;
    private volatile UUID lastInstance;

    AuditJournal(ObjectProvider<JdbcTemplate> db, ObjectMapper json, ObjectProvider<TransactionTemplate> transactions) {
        this.db = db.getIfAvailable();
        this.json = json;
        this.transactions = transactions;
    }

    record Timing(@JsonProperty("event_type") String type, String operation, String model,
                  @JsonProperty("document_id") String document, @JsonProperty("occurred_at") Instant at,
                  String status, @JsonProperty("error_code") String error, @JsonProperty("duration_ms") long duration) {}

    static long elapsed(long start) {
        return Math.max(0L, (System.nanoTime() - start) / 1_000_000);
    }

    static boolean allowed(String value, int size) {
        return value == null || (value.length() <= size && value.matches("[a-zA-Z0-9_.:-]+"));
    }

    static Timing[] decode(ObjectMapper mapper, String encoded) throws IOException {
        if (encoded.length() > 8192) {
            throw new IOException("Timing limit");
        }
        try (var stream = new GZIPInputStream(new ByteArrayInputStream(Base64.getUrlDecoder().decode(encoded)))) {
            var bytes = stream.readNBytes(65537);
            if (bytes.length > 65536) {
                throw new IOException("Timing limit");
            }
            var entries = mapper.readValue(bytes, Timing[].class);
            if (entries == null || entries.length > 128) {
                throw new IOException("Invalid count");
            }
            for (var t : entries) {
                if (t == null || t.at() == null || t.operation() == null || !allowed(t.operation(), 128)
                        || !Set.of("model.call", "document.check", "stage.check").contains(t.type())
                        || !Set.of("success", "failure").contains(t.status()) || t.duration() < 0
                        || !allowed(t.model(), 128) || !allowed(t.error(), 96)
                        || (t.document() != null && !t.document().matches("D17-[1-4]"))) {
                    throw new IOException("Invalid timing");
                }
            }
            return entries;
        }
    }

    private void insert(Trace trace, String service, Timing entry, Integer httpCode) {
        db.update("""
                INSERT INTO audit_events (occurred_at,service,session_id,request_id,run_id,authenticated,
                    source_ip,event_type,operation,status,http_status,error_code,duration_ms,model,project_id,document_id,
                    document_sha256,document_size,document_type)
                SELECT ?,?,?,?,?,false,?::inet,?,?,?,?,?,?,?,'D17',ref.id,
                       d.sha256,d.byte_count,CASE WHEN d.document_id IS NOT NULL THEN 'pdf' END
                FROM (VALUES (?::varchar)) AS ref(id)
                LEFT JOIN demo_documents d ON d.document_id=ref.id
                """, Timestamp.from(entry.at()), service, trace.session(), trace.request(), trace.run(),
                trace.network(), entry.type(), entry.operation(), entry.status(), httpCode,
                entry.error(), entry.duration(), entry.model(), entry.document());
    }

    void event(Trace trace, String type, String operation, String status, String error,
               Instant at, long duration, String model, String document, Integer http) {
        if (db == null) {
            return;
        }
        try {
            insert(trace, "gateway", new Timing(type, operation, model, document, at, status, error, duration), http);
        } catch (RuntimeException e) {
            log.error("audit_write_failure type={} request={} error={}", type, trace.request(), e.getClass().getSimpleName());
        }
    }

    void workspace(Trace trace, String operation, boolean authenticated, int code, Instant at, long duration) {
        if (db == null) {
            return;
        }
        String status = code == 401 || code == 403 ? "denied" : code >= 400 ? "failure" : "success";
        try {
            db.update("""
                    INSERT INTO audit_events (occurred_at,service,request_id,authenticated,source_ip,event_type,
                        operation,status,http_status,error_code,duration_ms)
                    VALUES (?,'gateway',?,?,?::inet,'workspace.request',?,?,?,?,?)
                    """, Timestamp.from(at), trace.request(), authenticated, trace.network(), operation, status,
                    code, code >= 400 ? "HTTP_" + code : null, duration);
        } catch (RuntimeException e) {
            log.error("audit_write_failure type=workspace.request request={} error={}", trace.request(), e.getClass().getSimpleName());
        }
    }

    void timings(HttpHeaders headers, boolean preparation) {
        if (db == null) {
            return;
        }
        try {
            String name = preparation ? "X-MMA-Preparation" : "X-MMA-Timings";
            var encoded = headers.firstValue(name);
            if (encoded.isEmpty()) {
                return;
            }
            UUID instance = preparation ? UUID.fromString(headers.firstValue("X-MMA-Instance").orElseThrow()) : null;
            if (instance != null && instance.equals(lastInstance)) {
                return;
            }
            Trace trace = preparation ? new Trace(null, instance, null, null) : Trace.current();
            var entries = decode(json, encoded.get());
            transactions.getObject().executeWithoutResult(tx -> {
                if (preparation && db.update("INSERT INTO worker_instances (instance_id) VALUES (?) ON CONFLICT DO NOTHING", instance) == 0) {
                    return;
                }
                for (var entry : entries) {
                    insert(trace, "worker", entry, null);
                }
            });
            if (preparation) {
                lastInstance = instance;
            }
        } catch (IOException | RuntimeException e) {
            log.warn("worker_timings_unavailable cause={}", e.getClass().getSimpleName());
            event(Trace.current(), "telemetry.error", "worker", "failure", "TIMINGS_UNAVAILABLE", Instant.now(), 0, null, null, null);
        }
    }
}
