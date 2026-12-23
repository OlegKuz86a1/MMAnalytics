package ru.macromind.demo;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.minio.BucketExistsArgs;
import io.minio.GetObjectArgs;
import io.minio.MakeBucketArgs;
import io.minio.MinioClient;
import io.minio.PutObjectArgs;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.stream.Collectors;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.env.Environment;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

@Service
@ConditionalOnProperty(name = "mma.persistence", havingValue = "true")
class ReportVault implements ApplicationRunner {
    private final Reports reports;
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private final MinioClient storage;
    private final TransactionTemplate transactions;
    private final String bucket;
    private final boolean workspace;
    private final Map<String, String> documents = new ConcurrentHashMap<>();

    ReportVault(Reports reports, JdbcTemplate db, ObjectMapper json, MinioClient storage,
                TransactionTemplate transactions, Environment env) {
        this.reports = reports;
        this.db = db;
        this.json = json;
        this.storage = storage;
        this.transactions = transactions;
        this.bucket = env.getRequiredProperty("MMA_S3_BUCKET");
        this.workspace = env.getProperty("mma.workspace.enabled", Boolean.class, false);
    }

    static String digest(byte[] data) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private void put(String key, byte[] bytes, String type) throws IOException {
        try {
            storage.putObject(PutObjectArgs.builder().bucket(bucket).object(key)
                    .stream(new ByteArrayInputStream(bytes), bytes.length, -1).contentType(type).build());
        } catch (Exception e) {
            throw new IOException("S3_WRITE_FAILURE");
        }
    }

    private byte[] get(String key, String expected) throws IOException {
        try (var in = storage.getObject(GetObjectArgs.builder().bucket(bucket).object(key).build())) {
            byte[] data = in.readNBytes(4194305);
            if (data.length > 4194304 || !digest(data).equals(expected)) {
                throw new IOException("S3_CONTENT_MISMATCH");
            }
            return data;
        } catch (Exception e) {
            throw new IOException("S3_READ_FAILURE");
        }
    }

    @Override
    public void run(ApplicationArguments args) throws Exception {
        if (!storage.bucketExists(BucketExistsArgs.builder().bucket(bucket).build())) {
            storage.makeBucket(MakeBucketArgs.builder().bucket(bucket).build());
        }
        if (workspace) {
            return;
        }
        for (int id = 1; id <= 4; id++) {
            byte[] bytes;
            try (var in = new ClassPathResource("demo/" + id + ".pdf").getInputStream()) {
                bytes = in.readAllBytes();
            }
            String sha = digest(bytes);
            String key = "demo/documents/" + sha + ".pdf";
            put(key, bytes, "application/pdf");
            db.update("""
                    INSERT INTO demo_documents(document_id,object_key,sha256,byte_count) VALUES (?,?,?,?)
                    ON CONFLICT (document_id) DO UPDATE SET object_key=excluded.object_key,
                    sha256=excluded.sha256, byte_count=excluded.byte_count, updated_at=clock_timestamp()
                    WHERE demo_documents.sha256 <> excluded.sha256
                    """, "D17-" + id, key, sha, bytes.length);
            documents.put(Integer.toString(id), sha);
        }
    }

    boolean ready() {
        try {
            return (workspace || documents.size() == 4) && Integer.valueOf(1).equals(db.queryForObject("SELECT 1", Integer.class))
                    && storage.bucketExists(BucketExistsArgs.builder().bucket(bucket).build());
        } catch (Exception unavailable) {
            return false;
        }
    }

    byte[] document(String id) throws IOException {
        var sha = documents.get(id);
        if (sha == null) {
            throw new IOException("MISSING_DOCUMENT");
        }
        return get("demo/documents/" + sha + ".pdf", sha);
    }

    void save(Trace trace, AnalysisReport report, long started) throws IOException {
        byte[] bytes = json.writeValueAsBytes(report);
        String key = "demo/reports/" + trace.run() + ".json";
        put(key, bytes, "application/json");
        var record = new ReportRecord(trace, report.model(), key, digest(bytes), AuditJournal.elapsed(started));
        transactions.executeWithoutResult(tx -> {
            reports.saveAndFlush(record);
            for (var version : report.versions()) {
                for (var item : version.items()) {
                    String ids = item.sources().stream().map(id -> "D17-" + id).collect(Collectors.joining(","));
                    db.update("""
                            INSERT INTO demo_findings(run_id, edition, topic, verdict, source_ids)
                            VALUES (?, ?, ?, ?, string_to_array(?, ','))
                            """, trace.run(), version.version(), item.key(), item.status(), ids);
                }
            }
        });
    }

    AnalysisReport load(UUID session, UUID runId) throws IOException {
        var record = reports.findById(runId).filter(r -> session.equals(r.sessionId))
                .orElseThrow(() -> new IOException("MISSING_REPORT"));
        return json.readValue(get(record.objectKey, record.sha256), AnalysisReport.class);
    }
}
