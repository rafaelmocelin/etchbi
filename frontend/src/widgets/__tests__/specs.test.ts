import widgetFixtures from "../../../../shared/widget-fixtures.json";

import { WIDGET_SCHEMAS } from "@/lib/widgetSpecs";

describe("widgetSpecs", () => {
  it.each(widgetFixtures.valid)(
    "parses valid fixture: $name",
    ({ spec, widget }) => {
      expect(WIDGET_SCHEMAS[widget].parse(spec)).toEqual(spec);
    },
  );

  it.each(widgetFixtures.invalid)(
    "rejects invalid fixture: $name",
    ({ spec, widget }) => {
      expect(() => WIDGET_SCHEMAS[widget].parse(spec)).toThrow();
    },
  );
});
