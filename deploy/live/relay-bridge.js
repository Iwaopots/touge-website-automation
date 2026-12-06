// Forward to the model relay (127.0.0.1:13090) for clients on the
// educoder-live bridge (10.89.0.0/24) and the host itself.
// Binds the host primary IP: the rootless podman bridge gateway (10.89.0.1)
// lives in the dshsandbox network namespace, not the host one, so a
// host-side process cannot bind it. No payload inspection, no header/body
// logging; only peer IPs are logged.
const net = require("node:net");
const ALLOW = (ip) => ip === "127.0.0.1" || ip === "::ffff:127.0.0.1" || ip === "10.1.0.11" || ip === "::ffff:10.1.0.11" || ip.startsWith("10.89.0.");
const server = net.createServer((c) => {
  const peer = c.remoteAddress || "?";
  if (!ALLOW(peer)) { console.error("relay-bridge denied peer:", peer); c.destroy(); return; }
  console.error("relay-bridge accepted peer:", peer);
  const up = net.connect(13090, "127.0.0.1");
  c.on("error", () => up.destroy());
  up.on("error", () => c.destroy());
  c.on("close", () => up.destroy());
  up.on("close", () => c.destroy());
  c.pipe(up).pipe(c);
});
server.on("error", (e) => { console.error("relay-bridge listen failed:", e.code); process.exit(1); });
server.listen(13090, "10.1.0.11", () => console.error("relay-bridge listening on 10.1.0.11:13090"));
