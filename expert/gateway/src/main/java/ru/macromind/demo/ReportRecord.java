package ru.macromind.demo;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.Instant;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;

@Entity
@Table(name = "demo_reports")
class ReportRecord {
    @Id
    UUID runId;
    UUID sessionId;
    UUID requestId;
    Instant createdAt;
    @Column(length = 128)
    String model;
    @Column(columnDefinition = "text")
    String objectKey;
    @Column(length = 64)
    String sha256;
    long durationMs;

    protected ReportRecord() {}

    ReportRecord(Trace trace, String model, String path, String digest, long elapsed) {
        this.runId = trace.run();
        this.sessionId = trace.session();
        this.requestId = trace.request();
        this.createdAt = Instant.now();
        this.model = model;
        this.objectKey = path;
        this.sha256 = digest;
        this.durationMs = elapsed;
    }
}

interface Reports extends JpaRepository<ReportRecord, UUID> {}
