const [endpoint, targetUrl] = process.argv.slice(2);

if (!endpoint || !targetUrl) {
  console.error("Usage: node api/cdp_fetch.mjs <cdp-endpoint> <url>");
  process.exit(2);
}

const base = endpoint.replace(/\/$/, "");

function fail(message) {
  console.error(message);
  process.exit(1);
}

const tabs = await (await fetch(`${base}/json/list`)).json();
const tab = tabs.find(
  (item) =>
    item.type === "page" &&
    item.webSocketDebuggerUrl &&
    item.url &&
    item.url.includes("putusan3.mahkamahagung.go.id"),
);

if (!tab) {
  fail("No open putusan3.mahkamahagung.go.id tab found in the CDP browser session.");
}

const ws = new WebSocket(tab.webSocketDebuggerUrl);
let nextId = 1;

function command(method, params = {}) {
  const id = nextId++;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`CDP timeout for ${method}`)), 45000);
    const onMessage = (event) => {
      const message = JSON.parse(event.data);
      if (message.id !== id) {
        return;
      }
      clearTimeout(timer);
      ws.removeEventListener("message", onMessage);
      if (message.error) {
        reject(new Error(JSON.stringify(message.error)));
        return;
      }
      resolve(message.result);
    };
    ws.addEventListener("message", onMessage);
    ws.send(JSON.stringify({ id, method, params }));
  });
}

await new Promise((resolve, reject) => {
  ws.addEventListener("open", resolve, { once: true });
  ws.addEventListener("error", reject, { once: true });
});

try {
  const expression = `
    (async () => {
      const response = await fetch(${JSON.stringify(targetUrl)}, { credentials: "include" });
      const text = await response.text();
      return JSON.stringify({ status: response.status, url: response.url, text });
    })()
  `;
  const result = await command("Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  const payload = JSON.parse(result.result.value);
  if (payload.status >= 400) {
    fail(`Browser fetch returned HTTP ${payload.status} for ${payload.url}`);
  }
  process.stdout.write(payload.text);
} finally {
  ws.close();
}
