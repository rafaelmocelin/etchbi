const fs = require("fs");
const { chromium } = require(
  process.cwd() + "/frontend/node_modules/@playwright/test",
);
(async () => {
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    const page = await browser.newPage();
    page.on("pageerror", (err) => console.error(err));
    await page.setContent("<iframe></iframe>");
    await page.evaluate(
      (html) => {
        const frame = document.querySelector("iframe");
        window.addEventListener("message", ({ data }) => {
          const send = (msg) =>
            frame.contentWindow.postMessage({ jsonrpc: "2.0", ...msg }, "*");
          if (data.method === "ui/initialize")
            send({
              id: data.id,
              result: {
                protocolVersion: data.params.protocolVersion,
                hostCapabilities: { openLinks: {} },
                hostInfo: { name: "Local smoke", version: "1" },
                hostContext: {},
              },
            });
          if (data.method === "ui/notifications/initialized") {
            window.deliver = (params) =>
              send({ method: "ui/notifications/tool-result", params });
            deliver({
              content: [],
              _meta: {
                "etchbi/visual": {
                  spec: {
                    widget: "single_number",
                    version: 1,
                    eyebrow: "",
                    label: "Synthetic daily KPI",
                    value: "1234",
                  },
                  link: "https://etchbi.example/visual/synthetic",
                },
              },
            });
          }
          if (data.method === "ui/open-link") {
            window.opened = data.params.url;
            send({ id: data.id, result: {} });
          }
        });
        frame.srcdoc = html;
      },
      fs.readFileSync("backend/mcp_server/widget_spike/widget.html", "utf8"),
    );
    const ui = page.frameLocator("iframe");
    console.log(
      await ui.locator(".widget-figure").innerText({ timeout: 5000 }),
    );
    await ui.getByText("Open in EtchBI").click();
    await page.waitForFunction(
      () => window.opened === "https://etchbi.example/visual/synthetic",
    );
    await page.evaluate(() => deliver({ content: [], isError: true }));
    await ui
      .getByText("Open the visual from the EtchBI link in the tool result.")
      .waitFor();
    if (await ui.locator(".widget-figure").count())
      throw Error("obsolete result");
    console.log(browser.version(), "link request and error fallback passed");
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
