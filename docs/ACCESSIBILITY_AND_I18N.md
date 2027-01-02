# Accessibility and Internationalization

## Accessibility

Lex is designed to remain usable across assistive technologies, high-contrast setups, and constrained terminals:

- **Plain-text & screen-reader mode (`--plain`):** Strips decorative borders, box-drawing characters, and ANSI styling so screen readers and braille displays read clean text without visual noise.
- **Color-free mode (`NO_COLOR` and `TERM=dumb`):** Honors the [NO_COLOR](https://no-color.org/) convention and `TERM=dumb`, suppressing ANSI color escape sequences and terminal theme probes.
- **Light and dark terminal themes:** Detects or lets users configure light/dark themes (`lex -light`, `lex -dark`, or `lex -auto`) for readable contrast on either background.
- **Structured output (`--json`):** Provides clean, machine-readable JSON for every major command, enabling external accessible front-ends and assistive scripts.
- **Web documentation (`apocalypse.press/lex/docs/`):** Generated with semantic HTML landmarks, clear heading hierarchy, keyboard-navigable links, and descriptive image `alt` text.

## Internationalization (i18n) and Unicode

- **Script and encoding support:** Lex uses UTF-8 throughout Python, SQLite, and Node.js. It natively stores, searches, and renders polytonic Greek (Septuagint, Byzantine/TR, Strong's), pointed Hebrew/Aramaic (Old Testament interlinear, Strong's), Latin (Vulgate), and English texts, with Unicode normalization for search matching.
- **Current UI localization status:** Lex's CLI menus, help text, and error messages are currently written in English only and are not yet extracted into a gettext/i18n message catalog. Because the CLI UI strings are not localized, the project does not yet claim full internationalization for end-user UI strings.
