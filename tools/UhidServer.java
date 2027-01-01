import java.io.*;
import java.nio.*;
import java.nio.channels.*;
import java.nio.file.*;

/** Virtual HID mouse + keyboard over /dev/uhid (runs as shell). */
public class UhidServer {
    static final int UHID_CREATE2 = 11, UHID_INPUT2 = 12, UHID_DESTROY = 2;
    static final int BUS_USB = 3;
    static final int EVENT_SIZE = 4380;
    static FileChannel mouseCh, kbdCh;
    static Thread mouseReader, kbdReader;
    static byte[] mouseButtons = new byte[5];
    static int lastX, lastY, lastWheel;

    static final int[] MOUSE_DESC = {
        0x05, 0x01, 0x09, 0x02, 0xA1, 0x01, 0x09, 0x01, 0xA1, 0x00,
        0x05, 0x09, 0x19, 0x01, 0x29, 0x05, 0x15, 0x00, 0x25, 0x01, 0x95, 0x05, 0x75, 0x01, 0x81, 0x02,
        0x95, 0x01, 0x75, 0x03, 0x81, 0x03,
        0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x09, 0x38, 0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x03, 0x81, 0x06,
        0xC0, 0xC0
    };

    static final int[] KBD_DESC = {
        0x05, 0x01, 0x09, 0x06, 0xA1, 0x01,
        0x05, 0x07, 0x19, 0xE0, 0x29, 0xE7, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x08, 0x81, 0x02,
        0x95, 0x01, 0x75, 0x08, 0x81, 0x01,
        0x95, 0x06, 0x75, 0x08, 0x15, 0x00, 0x25, 0x65, 0x05, 0x07, 0x19, 0x00, 0x29, 0x65, 0x81, 0x00,
        0xC0
    };

    static FileChannel create(String name, int[] desc, int vendor, int product) throws Exception {
        // Separate descriptors for writing events and reading kernel events:
        // a blocked read on the same FileChannel blocks concurrent writes on
        // Android's NIO implementation.
        FileChannel ch = FileChannel.open(Paths.get("/dev/uhid"), StandardOpenOption.WRITE);
        final FileChannel readCh = FileChannel.open(Paths.get("/dev/uhid"), StandardOpenOption.READ);
        ByteBuffer b = ByteBuffer.allocate(EVENT_SIZE).order(ByteOrder.LITTLE_ENDIAN);
        b.putInt(UHID_CREATE2);
        putFixed(b, name.getBytes("UTF-8"), 128);
        putFixed(b, "omarchy-remote".getBytes("UTF-8"), 64);
        putFixed(b, new byte[0], 64);
        b.putShort((short) desc.length);
        b.putShort((short) BUS_USB);
        b.putInt(vendor);
        b.putInt(product);
        b.putInt(1);
        b.putInt(0);
        for (int v : desc) b.put((byte) v);
        b.position(EVENT_SIZE);
        b.flip();
        while (b.hasRemaining()) ch.write(b);
        Thread t = new Thread(() -> {
            ByteBuffer r = ByteBuffer.allocate(EVENT_SIZE);
            try {
                while (true) {
                    r.clear();
                    int n = readCh.read(r);
                    if (n <= 0) break;
                }
            } catch (Exception ignored) {}
        });
        t.setDaemon(true);
        t.start();
        return ch;
    }

    static void putFixed(ByteBuffer b, byte[] data, int size) {
        b.put(data, 0, Math.min(size, data.length));
        for (int i = data.length; i < size; i++) b.put((byte) 0);
    }

    static void input(FileChannel ch, byte[] report) throws Exception {
        ByteBuffer b = ByteBuffer.allocate(EVENT_SIZE).order(ByteOrder.LITTLE_ENDIAN);
        b.putInt(UHID_INPUT2);
        b.putShort((short) report.length);
        b.put(report);
        b.position(EVENT_SIZE);
        b.flip();
        while (b.hasRemaining()) ch.write(b);
    }

    static void mouse(int buttons, int dx, int dy, int wheel) throws Exception {
        byte[] r = new byte[]{(byte) buttons, (byte) dx, (byte) dy, (byte) wheel};
        input(mouseCh, r);
    }

    public static void main(String[] args) throws Exception {
        int port = 0;
        String token = "";
        for (int i = 0; i < args.length; i++) {
            if ("--listen".equals(args[i]) && i + 1 < args.length) port = Integer.parseInt(args[++i]);
            if ("--token".equals(args[i]) && i + 1 < args.length) token = args[++i];
        }
        mouseCh = create("omarchy-remote mouse", MOUSE_DESC, 0x1209, 0x0001);
        kbdCh = create("omarchy-remote keyboard", KBD_DESC, 0x1209, 0x0002);
        System.out.println("READY");
        System.out.flush();
        if (port > 0) {
            java.net.ServerSocket server = new java.net.ServerSocket();
            server.setReuseAddress(true);
            server.bind(new java.net.InetSocketAddress("127.0.0.1", port));
            while (true) {
                java.net.Socket client = server.accept();
                try {
                    client.setTcpNoDelay(true);
                    BufferedReader br = new BufferedReader(
                        new InputStreamReader(client.getInputStream(), "UTF-8"));
                    PrintWriter out = new PrintWriter(
                        new java.io.OutputStreamWriter(client.getOutputStream(), "UTF-8"), true);
                    String first = br.readLine();
                    if (first == null || !first.equals("AUTH " + token)) {
                        out.println("DENIED");
                        client.close();
                        continue;
                    }
                    out.println("OK");
                    serve(br, out);
                    // One client per helper run (the mirror session): when it
                    // disconnects, clean up the virtual devices and exit.
                    return;
                } catch (Throwable t) {
                    System.out.println("client error " + t);
                    System.out.flush();
                } finally {
                    runCatching(client);
                }
            }
        } else {
            serve(new BufferedReader(new InputStreamReader(System.in)),
                  new PrintWriter(System.out, true));
        }
    }

    static void runCatching(java.net.Socket s) {
        try { s.close(); } catch (Exception ignored) {}
    }

    static void serve(BufferedReader br, PrintWriter out) throws Exception {
        System.out.println("serve start");
        System.out.flush();
        String line;
        int buttons = 0;
        while ((line = br.readLine()) != null) {
            System.out.println("CMD " + line);
            System.out.flush();
            line = line.trim();
            if (line.isEmpty()) continue;
            String[] p = line.split(" ");
            try {
                switch (p[0]) {
                    case "m": {
                        float dx = Float.parseFloat(p[1]), dy = Float.parseFloat(p[2]);
                        while (dx != 0 || dy != 0) {
                            int sx = (int) Math.max(-127, Math.min(127, dx));
                            int sy = (int) Math.max(-127, Math.min(127, dy));
                            mouse(buttons, sx, sy, 0);
                            dx -= sx; dy -= sy;
                        }
                        break;
                    }
                    case "down": {
                        int bit = Integer.parseInt(p[1]);
                        buttons |= bit;
                        mouse(buttons, 0, 0, 0);
                        break;
                    }
                    case "up": {
                        int bit = Integer.parseInt(p[1]);
                        buttons &= ~bit;
                        mouse(buttons, 0, 0, 0);
                        break;
                    }
                    case "click": {
                        int bit = Integer.parseInt(p[1]);
                        mouse(buttons | bit, 0, 0, 0);
                        mouse(buttons, 0, 0, 0);
                        break;
                    }
                    case "w": {
                        int dy = Integer.parseInt(p[1]);
                        while (dy != 0) {
                            int s = Math.max(-127, Math.min(127, dy));
                            mouse(buttons, 0, 0, s);
                            dy -= s;
                        }
                        break;
                    }
                    case "key": {
                        // args: modifier bitmask, up to 6 HID usage codes
                        int mods = p.length > 1 ? Integer.parseInt(p[1]) : 0;
                        byte[] r = new byte[8];
                        r[0] = (byte) mods;
                        for (int i = 2; i < p.length && i - 2 < 6; i++) {
                            r[i - 1] = (byte) Integer.parseInt(p[i]);
                        }
                        input(kbdCh, r);
                        break;
                    }
                    case "q": return;
                    default: out.println("ERR unknown"); out.flush(); continue;
                }
                out.println("OK");
            } catch (Throwable t) {
                out.println("ERR " + t);
            }
            out.flush();
        }
    }
}
