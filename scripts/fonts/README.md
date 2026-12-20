# Preview fonts

Synthetic SVG/PNG previews use Noto Sans Regular and Bold version 2.015, distributed
under the accompanying SIL Open Font License. These reference files and fixed grayscale,
slight-hinting Fontconfig settings prevent installed font versions or system fallback
fonts from changing visual baselines. The public SVG declares `Noto Sans, sans-serif`;
viewers may use their own fallback. No font is injected into public SVG content.

The preview generator requires Cairo and Fontconfig and sets `FONTCONFIG_FILE` before
the first Cairo rendering operation. Run it in a fresh process. When intentionally
changing reference fonts, review and regenerate all baselines together.
