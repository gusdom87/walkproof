# pdf/

Turns the pack's Markdown into a branded, Letter-size PDF: Markdown and front matter to HTML, then printed by a local Chrome (or Edge) through Playwright. `brand/comfi-stays/` holds the brand used for the Launch Pack. Fonts are under the SIL Open Font License 1.1 (licence texts in `fonts/`).

```
npm ci --prefix pdf          # once
node pdf/src/cli.mjs build <source.md> -o <out.pdf> --brand pdf/brand/comfi-stays/brand.yml
```
