// The copyright line at the bottom of every page (not in the Designer, to keep the canvas big: there it is in the
// account menu). The owner is the product name set in Admin → Name and look.
import { useBrand } from './brand.js';
import './site-footer.css';

export const copyrightLine = (name) => `© ${new Date().getFullYear()} ${name || 'Analysis'}.`;

export default function SiteFooter({ slim = false }) {
  const brand = useBrand();
  return (
    <footer className={`fx-foot ${slim ? 'slim' : ''}`} role="contentinfo">
      <span className="fx-foot-mark" aria-hidden="true"><i /><i /><i /></span>
      <span>{copyrightLine(brand.name)}</span>
      <span className="fx-foot-grow" />
      <span className="fx-foot-links">
        {brand.source && <a href={brand.source} target="_blank" rel="noopener noreferrer" title="Analysis is free software under the AGPL-3.0: its source code">Source code</a>}
        <a href="/home">Home</a>
      </span>
    </footer>
  );
}
