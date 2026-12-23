package ru.macromind.demo;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import io.minio.MinioClient;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import okhttp3.OkHttpClient;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;
import org.springframework.data.redis.connection.RedisStandaloneConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceClientConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;

@Configuration
@ConditionalOnProperty(name = "mma.persistence", havingValue = "true")
class StoreConfiguration {
    static String secret(Environment env, String name) throws IOException {
        var path = env.getProperty(name + "_FILE");
        String value = path == null ? env.getRequiredProperty(name) : Files.readString(Path.of(path)).stripTrailing();
        if (value.isBlank()) {
            throw new IllegalStateException("Missing " + name);
        }
        return value;
    }

    @Bean
    HikariDataSource dataSource(Environment env) throws IOException {
        HikariConfig config = new HikariConfig();
        config.setJdbcUrl(env.getRequiredProperty("MMA_JDBC_URL"));
        config.setUsername(env.getRequiredProperty("MMA_DB_USER"));
        config.setPassword(secret(env, "MMA_DB_PASSWORD"));
        config.setMaximumPoolSize(6);
        config.setConnectionTimeout(3000);
        config.addDataSourceProperty("connectTimeout", "3");
        config.addDataSourceProperty("socketTimeout", "15");
        return new HikariDataSource(config);
    }

    @Bean
    LettuceConnectionFactory redisConnectionFactory(Environment env) throws IOException {
        var redis = new RedisStandaloneConfiguration(env.getRequiredProperty("MMA_REDIS_HOST"),
                env.getProperty("MMA_REDIS_PORT", Integer.class, 6379));
        redis.setPassword(secret(env, "MMA_REDIS_PASSWORD"));
        var client = LettuceClientConfiguration.builder().commandTimeout(Duration.ofSeconds(2)).build();
        return new LettuceConnectionFactory(redis, client);
    }

    @Bean
    MinioClient objectStorage(Environment env) throws IOException {
        var client = new OkHttpClient.Builder().connectTimeout(Duration.ofSeconds(3))
                .callTimeout(Duration.ofSeconds(12)).followRedirects(false).build();
        return MinioClient.builder().endpoint(env.getRequiredProperty("MMA_S3_ENDPOINT"))
                .credentials(secret(env, "MMA_S3_ACCESS_KEY"), secret(env, "MMA_S3_SECRET_KEY"))
                .region(env.getProperty("MMA_S3_REGION", "us-east-1")).httpClient(client).build();
    }
}
