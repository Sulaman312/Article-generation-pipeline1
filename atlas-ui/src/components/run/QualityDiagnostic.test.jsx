import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import * as api from "../../services/api";
import {
  defaultExpandedForFindings,
  preflightPanelLabel,
  sortFindings,
} from "../../utils/preflightFindings";
import QualityDiagnostic from "./QualityDiagnostic";

vi.mock("../../services/api", () => ({ getQualityDiagnostic: vi.fn() }));

beforeEach(() => {
  sessionStorage.clear();
  api.getQualityDiagnostic.mockReset();
});

test("shows rejected output safely and highlights every offending occurrence", async () => {
  api.getQualityDiagnostic.mockResolvedValue({
    kind: "rejected",
    content: "This is <script>alert(1)</script>. This.",
    issues: [{ term: "This", severity: "error" }],
  });
  const { container } = render(
    <QualityDiagnostic client="c" runId="r" stepName="outline" />
  );
  await screen.findByText(/This output failed/);
  expect(container.querySelectorAll("mark")).toHaveLength(2);
  expect(container.querySelector("script")).toBeNull();
  expect(container.querySelector("pre").textContent).toContain("<script>");
});

test("identifies a fact-check contract failure separately from French errors", async () => {
  api.getQualityDiagnostic.mockResolvedValue({
    kind: "rejected",
    check: "fact_check",
    content: '{"issues":',
    message: "JSON incomplete",
    issues: [],
  });
  render(<QualityDiagnostic client="c" runId="r" stepName="fact_check" />);
  await screen.findByText(/Fact-check output could not be validated/);
  expect(screen.queryByText(/failed the French check/)).toBeNull();
});

test("defaults collapsed for advisory-only findings", async () => {
  api.getQualityDiagnostic.mockResolvedValue({
    kind: "advisory",
    language: "en",
    body_words: 3256,
    issues: [
      {
        rule: "layout_word_count",
        severity: "advisory",
        message: "Article ~3256 words vs competitor median_words=1721 (soft band).",
      },
      {
        rule: "no_original_value",
        severity: "warn",
        message: "No original assets provided ...",
      },
    ],
  });
  render(
    <QualityDiagnostic
      client="c"
      runId="r"
      stepName="lead_gen_check"
      language="en"
    />
  );
  const toggle = await screen.findByRole("button", { name: /Preflight findings/i });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText(/Hide details|Details/i)).toBeNull();
  expect(screen.getByText(/2 findings/i)).toBeTruthy();
  expect(screen.getByText(/3,?256w/i)).toBeTruthy();
  expect(screen.queryByText(/French preflight/i)).toBeNull();
});

test("defaults expanded when an error finding exists", async () => {
  api.getQualityDiagnostic.mockResolvedValue({
    kind: "preflight",
    language: "en",
    issues: [
      { term: "hero", severity: "error", source: "input:Notes", message: "bad term" },
      { rule: "layout_word_count", severity: "advisory", message: "long article" },
    ],
  });
  render(<QualityDiagnostic client="c" runId="r" stepName="topic_card" />);
  const toggle = await screen.findByRole("button", { name: /Preflight findings/i });
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getAllByText(/input:Notes: hero/i).length).toBeGreaterThanOrEqual(1);
  expect(screen.getByRole("list")).toBeTruthy();
});

test("orders findings by severity and shows top title on the bar", async () => {
  api.getQualityDiagnostic.mockResolvedValue({
    kind: "advisory",
    language: "en",
    issues: [
      { rule: "layout_word_count", severity: "advisory", message: "too long" },
      { rule: "no_original_value", severity: "warn", message: "missing assets" },
      { term: "hero", severity: "error", source: "input:Notes", message: "bad" },
    ],
  });
  render(<QualityDiagnostic client="c" runId="r" stepName="lead_gen_check" />);
  const toggle = await screen.findByRole("button", { name: /Preflight findings/i });
  // error forces expanded
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(within(toggle).getByText(/input:Notes: hero/i)).toBeTruthy();
  const items = screen.getAllByRole("listitem");
  expect(items[0].textContent).toMatch(/input:Notes: hero/i);
  expect(items[1].textContent).toMatch(/No Original Value/i);
  expect(items[2].textContent).toMatch(/Layout Word Count/i);
});

test("uses French label only for French articles", async () => {
  api.getQualityDiagnostic.mockResolvedValue({
    kind: "advisory",
    language: "fr",
    issues: [{ rule: "cta_offers", severity: "advisory", message: "cta" }],
  });
  render(
    <QualityDiagnostic
      client="c"
      runId="r"
      stepName="lead_gen_check"
      language="fr"
    />
  );
  await screen.findByRole("button", { name: /French preflight findings/i });
});

test("remembers expanded choice in sessionStorage", async () => {
  api.getQualityDiagnostic.mockResolvedValue({
    kind: "advisory",
    language: "en",
    issues: [{ rule: "cta_offers", severity: "advisory", message: "cta" }],
  });
  const { unmount } = render(
    <QualityDiagnostic client="c" runId="r" stepName="lead_gen_check" />
  );
  const toggle = await screen.findByRole("button", { name: /Preflight findings/i });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  unmount();
  render(<QualityDiagnostic client="c" runId="r" stepName="lead_gen_check" />);
  const again = await screen.findByRole("button", { name: /Preflight findings/i });
  expect(again).toHaveAttribute("aria-expanded", "true");
});

test("helper: severity order and default expand", () => {
  const sorted = sortFindings([
    { severity: "advisory", rule: "a" },
    { severity: "error", rule: "e" },
    { severity: "warn", rule: "w" },
  ]);
  expect(sorted.map((i) => i.rule)).toEqual(["e", "w", "a"]);
  expect(defaultExpandedForFindings([{ severity: "advisory" }])).toBe(false);
  expect(defaultExpandedForFindings([{ severity: "error" }])).toBe(true);
  expect(preflightPanelLabel({ kind: "advisory", language: "en" })).toBe(
    "Preflight findings"
  );
  expect(preflightPanelLabel({ kind: "advisory", language: "fr" })).toBe(
    "French preflight findings"
  );
});
