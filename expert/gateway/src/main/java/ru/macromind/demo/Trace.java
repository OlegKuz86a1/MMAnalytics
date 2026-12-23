package ru.macromind.demo;

import java.net.InetAddress;
import java.net.UnknownHostException;
import java.util.Arrays;
import java.util.UUID;

record Trace(UUID session, UUID request, UUID run, String network) {
    private static final ThreadLocal<Trace> active = new ThreadLocal<>();

    static Trace current() {
        var value = active.get();
        return value == null ? new Trace(null, UUID.randomUUID(), null, null) : value;
    }

    static void set(Trace trace) {
        active.set(trace);
    }

    static void clear() {
        active.remove();
    }

    static String mask(String source) {
        if (source == null || !source.matches("[0-9A-Fa-f:.]{2,45}") ||
                (!source.contains(":") && !source.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}"))) {
            return null;
        }
        try {
            byte[] address = InetAddress.getByName(source).getAddress();
            int prefix = address.length == 4 ? 3 : 6;
            Arrays.fill(address, prefix, address.length, (byte) 0);
            return InetAddress.getByAddress(address).getHostAddress() + "/" + prefix * 8;
        } catch (UnknownHostException ignored) {
            return null;
        }
    }

    Trace withSession(UUID id) {
        return new Trace(id, request, run, network);
    }

    Trace startRun() {
        return new Trace(session, request, UUID.randomUUID(), network);
    }
}
