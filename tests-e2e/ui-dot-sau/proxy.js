// Đứng thay nginx của production: /api, /uploads, /socket.io đi thẳng backend; còn lại sang Next.
const http = require("http");
const port = (url) => (/^\/(api|uploads|socket\.io)(\/|\?|$)/.test(url) ? 8000 : 3000);
const server = http.createServer((req, res) => {
  const up = http.request({ host: "127.0.0.1", port: port(req.url), path: req.url, method: req.method, headers: req.headers }, (r) => {
    res.writeHead(r.statusCode, r.headers);
    r.pipe(res);
  });
  up.on("error", () => { if (!res.headersSent) res.writeHead(502); res.end(); });
  req.pipe(up);
});
server.on("upgrade", (req, socket, head) => {
  const up = http.request({ host: "127.0.0.1", port: port(req.url), path: req.url, method: req.method, headers: req.headers });
  up.on("upgrade", (r, s, h) => {
    const lines = Object.entries(r.headers).flatMap(([k, v]) => [].concat(v).map((x) => `${k}: ${x}`));
    socket.write(`HTTP/1.1 101 Switching Protocols\r\n${lines.join("\r\n")}\r\n\r\n`);
    if (h.length) socket.write(h);
    if (head.length) s.write(head);
    s.pipe(socket); socket.pipe(s);
    s.on("error", () => socket.destroy()); socket.on("error", () => s.destroy());
  });
  up.on("error", () => socket.destroy());
  up.end();
});
server.listen(3001, "0.0.0.0");
