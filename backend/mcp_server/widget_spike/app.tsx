import { App } from "@modelcontextprotocol/ext-apps/app-with-deps";
import { createRoot } from "react-dom/client";
import { SingleNumber } from "@/widgets/SingleNumber";
import type { SingleNumberWidgetSpec } from "@/lib/widgetSpecs";

const app = new App({ name: "EtchBI single number", version: "1.0.0" }, {});
const root = createRoot(document.getElementById("visual")!);
const fallback = "Open the visual from the EtchBI link in the tool result.";

app.ontoolresult = (result) => {
  const visual = result._meta?.["etchbi/visual"] as
    | { spec: SingleNumberWidgetSpec; link: string }
    | undefined;
  if (result.isError || visual?.spec?.widget !== "single_number") {
    root.render(fallback);
    return;
  }
  root.render(
    <>
      <SingleNumber spec={visual.spec} />
      <button
        onClick={async () => {
          try {
            if (!(await app.openLink({ url: visual.link })).isError) return;
          } catch {
            /* The host can decline external navigation. */
          }
          document.getElementById("status")!.textContent = fallback;
        }}
      >
        Open in EtchBI
      </button>
    </>,
  );
  document.getElementById("status")!.textContent = "";
};
app.connect().catch(() => root.render(fallback));
