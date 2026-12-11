import { screenContent } from "./safety";

describe("screenContent link validation", () => {
  test.each([
    "https://example.com",
    "www.example.com/post",
    "example.com",
  ])("blocks links: %s", (content) => {
    expect(screenContent(content)).toMatchObject({
      ok: false,
      match: "link",
    });
  });

  test("allows ordinary text without a link", () => {
    expect(screenContent("A thought without a URL")).toEqual({ ok: true });
  });
});
