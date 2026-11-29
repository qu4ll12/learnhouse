import { describe, expect, test } from "bun:test";

import { mathliveToMaxima, maximaToTex, restoredChecks, stackPrevious } from "../lib/assignments/mathSteps.ts";

describe("stack chain", () => {
  test("previous carries the equation and every earlier step", () => {
    expect(stackPrevious("x^2-5*x+6=0", [])).toBe("x^2-5*x+6=0");
    expect(stackPrevious("x^2-5*x+6=0", ["(x-2)*(x-3)=0"])).toBe("x^2-5*x+6=0\n(x-2)*(x-3)=0");
  });

  const result = (status, terminal = false) => ({ status, feedback: "", example: null, terminal });

  // checkPrefix stub for a chain whose first `firstBad` steps (1-based) include the
  // first wrong one; records how many prefixes were requested.
  const prefixes = (firstBad) => {
    const asked = [];
    const fn = async (n) => (asked.push(n), result(n >= firstBad ? "invalid" : "valid"));
    return { fn, asked };
  };
  const none = async () => { throw new Error("a valid chain needs no extra request"); };

  test("a valid chain restores every line from one result", async () => {
    const checks = await restoredChecks(2, result("valid", true), none);
    expect(checks.map((c) => c.status)).toEqual(["valid", "valid"]);
    expect(checks.map((c) => c.terminal)).toEqual([false, true]);
    expect(await restoredChecks(0, result("valid"), none)).toEqual([]);
  });

  test("an invalid chain marks its first wrong line, not a later one", async () => {
    // Saved for an older equation: line 1 is already wrong for the current one.
    const first = prefixes(1);
    expect((await restoredChecks(2, result("invalid"), first.fn)).map((c) => c?.status)).toEqual(["invalid", undefined]);
    expect(first.asked).toEqual([1]);
    const last = prefixes(5);
    const checks = await restoredChecks(5, result("invalid"), last.fn);
    expect(checks.map((c) => c?.status)).toEqual(["valid", "valid", "valid", "valid", "invalid"]);
    expect(last.asked.length).toBeLessThanOrEqual(3);
    const middle = prefixes(3);
    expect((await restoredChecks(6, result("invalid"), middle.fn)).map((c) => c?.status))
      .toEqual(["valid", "valid", "invalid", undefined, undefined, undefined]);
    expect((await restoredChecks(1, result("unsupported"), none)).map((c) => c.status)).toEqual(["unsupported"]);
  });

  test("a checker outage marks nothing", async () => {
    expect(await restoredChecks(2, result("check_failed"), none)).toBeNull();
    expect(await restoredChecks(2, null, none)).toBeNull();
    expect(await restoredChecks(3, result("invalid"), async () => null)).toBeNull();
  });
});

describe("maximaToTex", () => {
  test("renders the supported equation types", () => {
    expect(maximaToTex("x^2-5*x+6=0")).toBe("x^{2}-5x+6=0");
    expect(maximaToTex("x^2/(x-1)=1/(x-1)")).toBe("\\frac{x^{2}}{x-1}=\\frac{1}{x-1}");
    expect(maximaToTex("abs(x-1)=3")).toBe("\\left|x-1\\right|=3");
    expect(maximaToTex("-2*x>=4")).toBe("-2x\\ge 4");
    expect(maximaToTex("x+y=3 and x-y=1")).toBe("x+y=3\\ \\text{and}\\ x-y=1");
    expect(maximaToTex("x^10=2*3")).toBe("x^{10}=2\\cdot 3");
  });

  test("renders / as a stacked \\frac of the adjacent operands", () => {
    expect(maximaToTex("x=-(7)/(2)")).toBe("x=-\\frac{7}{2}");
    expect(maximaToTex("x=-(7)/(2)")).not.toContain("/");
    expect(maximaToTex("((x-1))/((x+2))=3")).toBe("\\frac{x-1}{x+2}=3");
    expect(maximaToTex("(x^2-1)/(x-1)=0")).toBe("\\frac{x^{2}-1}{x-1}=0");
    expect(maximaToTex("1/2/3")).toBe("\\frac{\\frac{1}{2}}{3}");
    expect(maximaToTex("sqrt(x)/2")).toBe("\\frac{\\sqrt{x}}{2}");
    expect(maximaToTex("(x+1)^2/x^2")).toBe("\\frac{\\left(x+1\\right)^{2}}{x^{2}}");
    expect(maximaToTex("2*x/3")).toBe("2\\frac{x}{3}");
  });

  test("/ without both operands is not renderable", () => {
    for (const s of ["x=/2", "x/=2", "/2", "2/"]) expect(maximaToTex(s)).toBeNull();
  });

  test("renders Maxima solutions", () => {
    expect(maximaToTex("[x = 2-sqrt(3),x = sqrt(3)+2]")).toBe("[x=2-\\sqrt{3},\\ x=\\sqrt{3}+2]");
    expect(maximaToTex("[x = %i,x = -%i]")).toBe("[x=i,\\ x=-i]");
    expect(maximaToTex("emptyset")).toBe("\\varnothing ");
  });

  test("maximaToTex renders MathLive-shaped steps", () => {
    for (const s of ["((x-1))/((x+2))=3", "x=-(7)/(2)", "-2 * x=7", "x^(10)=1", "(x-2)(x-3)<0", "2abs(x)=4"])
      expect(maximaToTex(s)).not.toBeNull();
  });

  test("falls back to raw text on anything unexpected", () => {
    expect(maximaToTex("x=\\href{a}{b}")).toBeNull();
    expect(maximaToTex("(x+1=2")).toBeNull();
    expect(maximaToTex("x+1)=2")).toBeNull();
    expect(maximaToTex("x^=2")).toBeNull();
    expect(maximaToTex("x:1")).toBeNull();
  });
});

describe("mathliveToMaxima", () => {
  test("passes STACK-ready ascii-math through", () => {
    expect(mathliveToMaxima("((x-1))/((x+2))=3")).toBe("((x-1))/((x+2))=3");
    expect(mathliveToMaxima("x=2 or x=3")).toBe("x=2 or x=3");
    expect(mathliveToMaxima("x^(10)=1")).toBe("x^(10)=1");
  });
  test("normalises whitespace", () => {
    expect(mathliveToMaxima("  -2 *  x=7 ")).toBe("-2 * x=7");
  });
  test("turns |...| into abs(...)", () => {
    expect(mathliveToMaxima("|x-1|=3")).toBe("abs(x-1)=3");
    expect(mathliveToMaxima("2|x|=4")).toBe("2abs(x)=4");
    expect(mathliveToMaxima("|x|+|y|=1")).toBe("abs(x)+abs(y)=1");
    expect(mathliveToMaxima("||x|-1|=2")).toBe("abs(abs(x)-1)=2");
  });
  test("leaves an unmatched bar for the server to reject", () => {
    expect(mathliveToMaxima("|x-1=3")).toBe("|x-1=3");
  });
});
