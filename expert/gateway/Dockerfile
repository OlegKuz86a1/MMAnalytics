FROM node:22-bookworm-slim AS ui
WORKDIR /workspace/front
COPY front/package*.json ./
RUN npm ci --no-audit --no-fund
COPY prototype/ /workspace/prototype/
COPY front/ ./
RUN node --test tests/expert.test.js && npx --no-install vite build --config vite.expert.config.js && npx --no-install vite build --config vite.home.config.js

FROM maven:3.9-eclipse-temurin-21 AS java
WORKDIR /workspace
COPY expert/gateway/pom.xml ./
COPY expert/gateway/src/ src/
COPY --from=ui /workspace/front/dist-expert/ src/main/resources/static/
COPY --from=ui /workspace/front/dist-home/ src/main/resources/workspace/
RUN mvn -B -ntp package

FROM eclipse-temurin:21-jre-jammy
WORKDIR /opt/mma
COPY --from=java /workspace/target/expert-gateway.jar ./app.jar
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["java","-XX:MaxRAMPercentage=65","-jar","/opt/mma/app.jar"]
