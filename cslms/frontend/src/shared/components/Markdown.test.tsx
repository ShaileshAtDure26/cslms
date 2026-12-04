import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { parseDuration } from "../../workspace/components/WorkItemWidgets";
import { Markdown } from "./Markdown";

const html = (text: string, linkKeys = false) =>
  renderToStaticMarkup(<MemoryRouter><Markdown text={text} linkKeys={linkKeys} /></MemoryRouter>);

describe("Markdown (safe subset)", () => {
  it("never renders raw HTML", () => {
    const out = html('<img src=x onerror="alert(1)"><script>alert(2)</script>');
    expect(out).not.toContain("<img");
    expect(out).not.toContain("<script");
    expect(out).toContain("&lt;script&gt;");
  });
  it("refuses javascript: links but allows https and mailto", () => {
    expect(html("[x](javascript:alert(1))")).not.toContain("href");
    expect(html("[docs](https://example.com/a)")).toContain('href="https://example.com/a"');
    expect(html("[docs](https://example.com)")).toContain('rel="noopener noreferrer nofollow"');
    expect(html("[mail](mailto:a@b.c)")).toContain('href="mailto:a@b.c"');
  });
  it("formats lists, code, emphasis and mentions", () => {
    const out = html("**Bold** and *it* `x<y`\n\n- one\n- two\n\n```\nraw <b>\n```\n\n@Dev Two please check");
    expect(out).toContain("<strong>Bold</strong>");
    expect(out).toContain("<em>it</em>");
    expect(out).toContain("<code class=\"mono\">x&lt;y</code>");
    expect(out).toContain("<ul><li>one</li><li>two</li></ul>");
    expect(out).toContain("raw &lt;b&gt;");
    expect(out).toContain('<span class="mention">@Dev Two</span>');
  });
  it("links work-item keys only when asked (never in the customer portal)", () => {
    expect(html("See CORE-12", true)).toContain('href="/tickets/CORE-12"');
    expect(html("See CORE-12", false)).not.toContain("href");
  });
});

describe("parseDuration", () => {
  it.each([["90", 90], ["1h", 60], ["1h 30m", 90], ["1.5h", 90], ["45m", 45], ["2h15m", 135]])("%s → %d", (s, m) => {
    expect(parseDuration(s)).toBe(m);
  });
  it("rejects nonsense", () => { expect(parseDuration("soon")).toBeNull(); expect(parseDuration("")).toBeNull(); });
});

describe("import helpers", () => {
  it("reads a quoted CSV header and suggests a mapping", async () => {
    const { csvHeader, suggestMapping } = await import("../../workspace/components/ImportDialog");
    const h = csvHeader('﻿Ref,"Title, short",Issue Type,Priority\r\nX-1,"a, b",Bug,High\n');
    expect(h).toEqual(["Ref", "Title, short", "Issue Type", "Priority"]);
    expect(suggestMapping(["Summary", "Issue Type", "Status", "Issue key"])).toEqual(
      { title: "Summary", type: "Issue Type", status: "Status", external_key: "Issue key" });
  });
});
