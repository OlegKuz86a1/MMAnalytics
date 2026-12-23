package ru.macromind.demo;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.hasSize;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import jakarta.servlet.http.Cookie;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;

@SpringBootTest(properties = {
        "demo.live=false", "demo.origin=https://demo.example.invalid", "demo.secure-cookie=true",
        "demo.model=qwen4", "demo.starts-per-minute=15", "demo.trust-proxy=false"
})
@AutoConfigureMockMvc
class GatewayTest {
    private static final String SESSION = "/api/demo/session";
    private static final String RUN = "/api/demo/run";
    private static final String NAME = "__Host-mma-expert";

    @Autowired
    MockMvc http;

    private Cookie enter() throws Exception {
        var response = http.perform(post(SESSION).header("X-Demo", "1")
                        .header("Origin", "https://demo.example.invalid")
                        .header("Sec-Fetch-Site", "same-origin"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.active").value(true))
                .andExpect(jsonPath("$.status").value("idle"))
                .andExpect(jsonPath("$.expiresAt").isString())
                .andExpect(jsonPath("$.liveEnabled").value(false))
                .andExpect(header().string("Set-Cookie", containsString("Secure")))
                .andExpect(header().string("Set-Cookie", containsString("HttpOnly")))
                .andExpect(header().string("Set-Cookie", containsString("SameSite=Strict")))
                .andExpect(header().string("Cache-Control", "no-store"))
                .andReturn().getResponse();
        return response.getCookie(NAME);
    }

    @Test
    void anonymousClientCanOnlySeePublicState() throws Exception {
        http.perform(get("/health")).andExpect(status().isOk())
                .andExpect(jsonPath("$.ready").value(true))
                .andExpect(jsonPath("$.busy").value(false))
                .andExpect(jsonPath("$.liveEnabled").value(false));
        http.perform(get(SESSION)).andExpect(jsonPath("$.active").value(false));
        http.perform(get("/api/demo/example")).andExpect(status().isUnauthorized());
        http.perform(get("/api/demo/documents/1")).andExpect(status().isUnauthorized());
        http.perform(post(RUN).header("X-Demo", "1")).andExpect(status().isUnauthorized());
    }

    @Test
    void requireSameOriginAndCsrfHeader() throws Exception {
        http.perform(post(SESSION)).andExpect(status().isForbidden());
        http.perform(post(SESSION).header("X-Demo", "1").header("Sec-Fetch-Site", "cross-site"))
                .andExpect(status().isForbidden());
        http.perform(post(SESSION).header("X-Demo", "1").header("Origin", "https://elsewhere.test"))
                .andExpect(status().isForbidden());
        Cookie guest = enter();
        http.perform(delete(SESSION).cookie(guest)).andExpect(status().isForbidden());
        http.perform(post(RUN).cookie(guest)).andExpect(status().isForbidden());
        http.perform(get(SESSION).cookie(guest)).andExpect(jsonPath("$.active").value(true));
    }

    @Test
    void independentSessionsAndImmediateRevocation() throws Exception {
        Cookie first = enter();
        Cookie second = enter();
        assertNotEquals(first.getValue(), second.getValue());
        http.perform(post(SESSION).header("X-Demo", "1").cookie(first))
                .andExpect(header().doesNotExist("Set-Cookie"));
        http.perform(post(RUN).header("X-Demo", "1").cookie(first))
                .andExpect(status().isServiceUnavailable());
        http.perform(delete(SESSION).header("X-Demo", "1").cookie(first))
                .andExpect(status().isNoContent())
                .andExpect(cookie().maxAge(NAME, 0));
        http.perform(get(SESSION).cookie(first)).andExpect(jsonPath("$.active").value(false));
        http.perform(get("/api/demo/example").cookie(first)).andExpect(status().isUnauthorized());
        http.perform(get(SESSION).cookie(second)).andExpect(jsonPath("$.active").value(true));
    }

    @Test
    void demoServesOnlyFixedExamplesAndTheirEvidence() throws Exception {
        Cookie guest = enter();
        http.perform(get("/api/demo/example").cookie(guest))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.versions", hasSize(2)))
                .andExpect(jsonPath("$.versions[0].items[1].status").value("unconfirmed"))
                .andExpect(jsonPath("$.versions[1].items[1].status").value("confirmed"));
        for (int id = 1; id <= 4; id++) {
            var bytes = http.perform(get("/api/demo/documents/" + id).cookie(guest))
                    .andExpect(status().isOk())
                    .andExpect(content().contentType(MediaType.APPLICATION_PDF))
                    .andReturn().getResponse().getContentAsByteArray();
            assertTrue(bytes.length > 1000);
            assertEquals('%', bytes[0]);
        }
        http.perform(get("/api/demo/documents/5").cookie(guest)).andExpect(status().isNotFound());
        http.perform(get("/demo/1.pdf").cookie(guest)).andExpect(status().isNotFound());
        http.perform(get("/api/v1/pitchdeck/projects").cookie(guest)).andExpect(status().isNotFound());
        http.perform(get("/api/v2/research").cookie(guest)).andExpect(status().isNotFound());
        http.perform(get("/assets/workspace-probe.js").cookie(guest)).andExpect(status().isNotFound());
    }
}
