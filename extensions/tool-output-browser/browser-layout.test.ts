import assert from "node:assert/strict";
import test from "node:test";
import { stripVTControlCharacters as plain } from "node:util";
import { visibleWidth, type TUI } from "@earendil-works/pi-tui";
import { browserFrame } from "./browser-layout.ts";
import { collectToolOutputs, ToolOutputBrowser, type ToolOutputRecord } from "./index.ts";

const host = new URL(".", import.meta.resolve("@earendil-works/pi-coding-agent"));
const { KeybindingsManager } = await import(new URL("core/keybindings.js", host).href);
const { getThemeByName } = await import(new URL("modes/interactive/theme/theme.js", host).href);
const theme = getThemeByName("dark");
const tui = { terminal: { rows: 40, columns: 80 }, requestRender() {} } as unknown as TUI;
const record: ToolOutputRecord = {
	entryId: "entry",
	sequence: 1,
	toolCallId: "call",
	toolName: "read",
	arguments: { path: "src/世界.ts" },
	content: [],
	details: { test: true },
	isError: false,
	timestamp: 0,
	output: Array.from({ length: 100 }, (_, i) => `${i} 世界 é 🧊`).join("\n"),
	searchText: "read src/世界.ts",
};

test("structured and nested results are collected, searchable, and available in detail tabs", () => {
	const results = collectToolOutputs({
		sessionManager: {
			getBranch: () => [
				{
					id: "s",
					type: "message",
					message: {
						role: "toolResult",
						toolCallId: "nested",
						toolName: "codemode",
						content: [],
						structuredContent: { value: "structured-value" },
						nestedCalls: { calls: [{ name: "child-tool" }] },
					},
				},
			],
		},
	} as never);
	assert.match(results[0].searchText, /structured-value/);
	assert.match(results[0].searchText, /child-tool/);
	const browser = new ToolOutputBrowser(
		tui,
		() => theme,
		new KeybindingsManager(),
		results,
		"",
		() => {},
	);
	browser.handleInput("\r");
	for (let i = 0; i < 3; i++) browser.handleInput("\t");
	assert.match(browser.render(100).map(plain).join("\n"), /structured-value/);
	browser.handleInput("\t");
	assert.match(browser.render(100).map(plain).join("\n"), /child-tool/);
});

test("search indexes large repeated output once without changing structured or nested views", () => {
	const output = "unique-output-line\n".repeat(20_000);
	const structuredContent = { output, exit_code: 17, extra: "structured-only" };
	const nestedCalls = [{ result: { output }, extra: "nested-only" }];
	const [result] = collectToolOutputs({
		sessionManager: {
			getBranch: () => [
				{
					id: "bash",
					type: "message",
					message: {
						role: "toolResult",
						toolCallId: "bash",
						toolName: "bash",
						content: [{ type: "text", text: output + "\nCommand exited with code 17" }],
						structuredContent,
						nestedCalls,
					},
				},
			],
		},
	} as never);
	assert.equal(result.searchText.split("unique-output-line").length - 1, 20_000);
	assert.ok(result.searchText.length < output.length + 300);
	assert.match(result.searchText, /structured-only/);
	assert.match(result.searchText, /nested-only/);
	assert.match(result.searchText, /exit_code/);
	assert.equal(result.structuredContent, structuredContent);
	assert.equal(result.nestedCalls, nestedCalls);
});

test("detail navigation honors remapped cancel and selection bindings", () => {
	const kb = new KeybindingsManager({ "tui.select.cancel": ["ctrl+q"], "tui.select.down": ["ctrl+n"] });
	const browser = new ToolOutputBrowser(
		tui,
		() => theme,
		kb,
		[record],
		"",
		() => {},
	);
	browser.handleInput("\r");
	browser.handleInput("\x0e");
	assert.match(browser.render(100).map(plain).join("\n"), /2-\d+\/100/);
	browser.handleInput("\x11");
	assert.match(browser.render(100).map(plain).join("\n"), /Tool output/);
});

test("open-sided frames fit tiny and wide terminals without vertical rails", () => {
	for (const width of [0, 1, 2, 10, 40, 80, 120, 160]) {
		const frame = browserFrame(width, theme);
		for (const line of [frame.rule(), frame.row("世界 é 🧊".repeat(30), true)]) {
			assert.ok(visibleWidth(line) <= width);
			assert.doesNotMatch(plain(line), /[│╭╰╮╯]/);
		}
	}
});

test("list, filtering, detail tabs, scrolling, back, close and theme refresh still work", () => {
	let closed = false;
	let activeTheme = theme;
	const browser = new ToolOutputBrowser(
		tui,
		() => activeTheme,
		new KeybindingsManager(),
		[record],
		"",
		() => {
			closed = true;
		},
	);
	browser.focused = true;
	assert.ok(
		browser.render(80).some((line) => line.includes(theme.fg("accent", "›"))),
		"selected row marker",
	);
	for (const width of [0, 1, 2, 10, 40, 80, 120, 160])
		for (const line of browser.render(width)) assert.ok(visibleWidth(line) <= width);
	browser.handleInput("\r");
	assert.match(browser.render(80).map(plain).join("\n"), /0 世界/);
	browser.handleInput("G");
	assert.match(browser.render(80).map(plain).join("\n"), /99 世界/);
	browser.handleInput("\t");
	assert.match(browser.render(80).map(plain).join("\n"), /src\/世界.ts/);
	browser.handleInput("\t");
	assert.match(browser.render(80).map(plain).join("\n"), /"test": true/);
	activeTheme = getThemeByName("light");
	browser.invalidate();
	for (const width of [0, 1, 2, 10, 40, 80, 120, 160])
		for (const line of browser.render(width)) assert.ok(visibleWidth(line) <= width);
	browser.handleInput("\x1b");
	browser.handleInput("not-found");
	assert.match(browser.render(80).map(plain).join("\n"), /No matching/);
	browser.handleInput("\x03");
	assert.equal(closed, true);
});

test("ranked search with highlights, filter chips, multi-select copy, and opening marked results", async () => {
	const records: ToolOutputRecord[] = [
		{
			...record,
			entryId: "a",
			sequence: 1,
			toolName: "bash",
			output: "npm test passed",
			searchText: "bash\nnpm test passed",
			isError: false,
		},
		{
			...record,
			entryId: "b",
			sequence: 2,
			toolName: "read",
			output: "export const testing = 1",
			searchText: "read\nexport const testing = 1",
			isError: false,
		},
		{
			...record,
			entryId: "c",
			sequence: 3,
			toolName: "bash",
			output: "error: tests failed",
			searchText: "bash\nerror: tests failed",
			isError: true,
		},
	];
	const copied: string[] = [];
	const browser = new ToolOutputBrowser(
		tui,
		() => theme,
		new KeybindingsManager(),
		records,
		"",
		() => {},
		async (text) => void copied.push(text),
	);
	browser.focused = true;
	for (const char of "test") browser.handleInput(char);
	const lines = browser.render(120).map(plain);
	assert.match(lines[0]!, /Tool output +3\/3/u);
	assert.match(lines[2]!, /⌃F filter {2}1 ○ bash {3}2 ○ read {3}3 ○ errors only/u);
	browser.handleInput("\x06");
	browser.handleInput("3");
	assert.match(browser.render(120).map(plain)[0]!, /1\/3/u, "errors only");
	browser.handleInput("\x06");
	browser.handleInput("3");
	browser.handleInput("\t");
	browser.handleInput("\t");
	browser.handleInput("\x19");
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(copied.length, 1);
	assert.equal(copied[0]!.split("\n\n").length, 2);
	browser.handleInput("\r");
	const detail = browser.render(120).map(plain).join("\n");
	assert.match(detail, /#\d bash|#\d read/u);
	browser.handleInput("n");
	browser.handleInput("\x1b");
	assert.match(browser.render(120).map(plain)[0]!, /Tool output/u, "Esc returns to the list");
});

test("embedded detail mode supports wheel scroll, Kitty CSI-u G, and exact Popup body height", () => {
	const browser = new ToolOutputBrowser(
		tui,
		() => theme,
		new KeybindingsManager(),
		[record],
		"",
		() => {},
		undefined,
		true,
	);
	assert.deepEqual(browser.heading(), { kind: "Tool output", meta: "1/1" });
	assert.equal(browser.renderBody(100, 14).length, 14);
	browser.handleInput("\r");
	assert.deepEqual(browser.heading(), { kind: "#1", title: "read", meta: "ok · output" });
	const initial = browser.renderBody(100, 14);
	assert.equal(initial.length, 14);
	const wheel = browser.handleMouse({
		type: "wheel",
		wheelDelta: 5,
		x: 10,
		y: 5,
		screenX: 10,
		screenY: 5,
		width: 100,
		height: 14,
		shift: false,
		alt: false,
		ctrl: false,
	});
	assert.deepEqual(wheel, { handled: true, render: true });
	assert.match(browser.renderBody(100, 14).map(plain).join("\n"), /6-\d+\/100/u);
	browser.handleInput("\x1b[71;2u"); // Kitty CSI-u Shift+G
	assert.match(browser.renderBody(100, 14).map(plain).join("\n"), /99 世界/u);
});
