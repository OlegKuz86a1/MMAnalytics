package ru.macromind.demo;

import java.util.HashSet;
import java.util.List;
import java.util.Set;

record AnalysisReport(List<Version> versions, String model) {
    private static final Set<String> KEYS = Set.of("delivery", "payment", "plan");
    private static final Set<String> STATUSES = Set.of("confirmed", "unconfirmed", "planned", "conflict");

    record Version(int version, List<Item> items, String request) {}

    record Item(String key, String status, String text, List<Integer> sources) {}

    AnalysisReport {
        require(model != null && !model.isBlank() && model.length() <= 100);
        require(versions != null && versions.size() == 2);
        for (int i = 0; i < versions.size(); i++) {
            Version version = versions.get(i);
            require(version != null && version.version() == i + 1);
            require(version.request() != null && version.request().length() <= 2000);
            require(version.items() != null && version.items().size() == KEYS.size());
            var remaining = new HashSet<>(KEYS);
            for (Item item : version.items()) {
                require(item != null && remaining.remove(item.key()));
                require(item.status() != null && STATUSES.contains(item.status()));
                require(item.text() != null && !item.text().isBlank() && item.text().length() <= 2000);
                require(item.sources() != null && !item.sources().isEmpty() && item.sources().size() <= 4);
                for (Integer id : item.sources()) {
                    require(id != null && id >= 1 && id <= 3 + i);
                }
            }
        }
    }

    private static void require(boolean valid) {
        if (!valid) {
            throw new IllegalArgumentException("Invalid D-17 report");
        }
    }
}
