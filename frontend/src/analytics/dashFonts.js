// The fonts a dashboard can use without a file from the server, and how a font's name becomes CSS.
export const KIND_FONTS = {
  sans: 'ui-sans-serif, system-ui, "Segoe UI", Roboto, Arial, sans-serif',
  serif: 'Georgia, "Times New Roman", serif',
  mono: 'ui-monospace, Consolas, "Cascadia Code", monospace',
  rounded: '"Nunito", "Segoe UI Rounded", ui-rounded, system-ui, sans-serif',
};
export const COMMON_FONTS = ['Arial', 'Calibri', 'Cambria', 'Courier New', 'Georgia', 'Segoe UI', 'Tahoma', 'Times New Roman', 'Trebuchet MS', 'Verdana'];

/** A kind (sans, serif…), or the name of a font with a fallback. */
export const fontCss = (name) => KIND_FONTS[name] || `"${String(name).replace(/["\\;{}]/g, '')}", system-ui, sans-serif`;

/** Does this dashboard use a font that may have to come from the server? */
export const usesOwnFont = (theme, tiles = []) => [theme?.font, ...tiles.map((t) => t.options?.style?.titleFont)]
  .some((name) => name && name !== 'theme' && !KIND_FONTS[name] && !COMMON_FONTS.includes(name));
