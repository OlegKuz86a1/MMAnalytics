package ru.macromind.demo;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Service;

@Service
@ConditionalOnProperty(name = "mma.persistence", havingValue = "true")
class SessionCache {
    record State(UUID id, Instant expiresAt, String status, UUID runId) {}

    private static final DefaultRedisScript<Long> LIMIT = new DefaultRedisScript<>("""
            local time = redis.call('TIME')
            local now = time[1] * 1000 + math.floor(time[2] / 1000)
            redis.call('ZREMRANGEBYSCORE',KEYS[1],'-inf',now-tonumber(ARGV[1]))
            if redis.call('ZCARD',KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
            redis.call('ZADD',KEYS[1],now,ARGV[3])
            redis.call('PEXPIRE',KEYS[1],ARGV[1])
            return 1
            """, Long.class);
    private final StringRedisTemplate redis;
    private final ObjectMapper json;

    SessionCache(StringRedisTemplate redis, ObjectMapper json) {
        this.redis = redis;
        this.json = json;
    }

    private static String key(String group, String value) {
        return "mma:expert:" + group + ":" + ReportVault.digest(value.getBytes(StandardCharsets.UTF_8));
    }

    boolean ready() {
        redis.hasKey("mma:expert:health");
        return true;
    }

    boolean charge(String group, String address, Duration period, int limit) {
        Long result = redis.execute(LIMIT, List.of(key(group, address)), Long.toString(period.toMillis()),
                Integer.toString(limit), UUID.randomUUID().toString());
        return Long.valueOf(1).equals(result);
    }

    void forget(String token) {
        redis.delete(key("session", token));
    }

    void save(String token, State state, Instant now) {
        long ttl = Duration.between(now, state.expiresAt()).toMillis();
        if (ttl < 1) {
            forget(token);
            return;
        }
        try {
            redis.opsForValue().set(key("session", token), json.writeValueAsString(state), Duration.ofMillis(ttl));
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("SESSION_ENCODING");
        }
    }

    State load(String token) {
        String raw = redis.opsForValue().get(key("session", token));
        if (raw == null) {
            return null;
        }
        try {
            return json.readValue(raw, State.class);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("SESSION_DECODING");
        }
    }
}
