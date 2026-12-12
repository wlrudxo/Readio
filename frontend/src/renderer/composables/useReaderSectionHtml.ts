import { apiUrl } from "../lib/api";
import type { ReaderDocumentSection } from "../types/viewer";

const ABSOLUTE_URL_PATTERN = /^(?:[a-z][a-z0-9+.-]*:|\/\/|#|data:|blob:)/i;
const CSS_URL_PATTERN = /url\((['"]?)(.*?)\1\)/gi;
const DIRECT_SRC_SELECTOR = [
  "img[src]",
  "audio[src]",
  "video[src]",
  "source[src]",
  "track[src]",
  "embed[src]",
  "iframe[src]",
].join(",");

function rewriteAssetUrl(bookId: string, rawValue: string, assetBasePath: string) {
  const value = String(rawValue || "").trim();
  if (!value || ABSOLUTE_URL_PATTERN.test(value)) return value;

  const basePath = assetBasePath ? `${assetBasePath.replace(/\/+$/, "")}/` : "";
  return new URL(
    value,
    apiUrl(`/books/${encodeURIComponent(bookId)}/viewer/file/${basePath}`),
  ).toString();
}

function rewriteSrcset(bookId: string, rawValue: string, assetBasePath: string) {
  return String(rawValue || "")
    .split(",")
    .map((entry) => {
      const trimmed = entry.trim();
      if (!trimmed) return "";
      const [urlPart, descriptor] = trimmed.split(/\s+/, 2);
      const rewritten = rewriteAssetUrl(bookId, urlPart, assetBasePath);
      return descriptor ? `${rewritten} ${descriptor}` : rewritten;
    })
    .filter(Boolean)
    .join(", ");
}

function rewriteStyleUrls(bookId: string, rawValue: string, assetBasePath: string) {
  return String(rawValue || "").replace(CSS_URL_PATTERN, (_match, quote: string, urlValue: string) => {
    const rewritten = rewriteAssetUrl(bookId, urlValue, assetBasePath);
    const wrappedQuote = quote || "";
    return `url(${wrappedQuote}${rewritten}${wrappedQuote})`;
  });
}

function rewriteAttribute(
  root: ParentNode,
  selector: string,
  attribute: string,
  bookId: string,
  assetBasePath: string,
  transform: (bookId: string, value: string, assetBasePath: string) => string = rewriteAssetUrl,
) {
  for (const node of root.querySelectorAll<HTMLElement>(selector)) {
    const value = node.getAttribute(attribute);
    if (!value) continue;
    node.setAttribute(attribute, transform(bookId, value, assetBasePath));
  }
}

function classifyGaijiImages(root: ParentNode) {
  for (const node of root.querySelectorAll<HTMLImageElement>("img.gaiji, img.gaiji-line, img.gaiji-wide")) {
    node.classList.add("reader-gaiji");
    if (node.classList.contains("gaiji-line")) {
      node.classList.add("reader-gaiji-line");
    }
    if (node.classList.contains("gaiji-wide")) {
      node.classList.add("reader-gaiji-wide");
    }
    if (/gaiji-cid739\.png(?:$|[?#])/i.test(node.getAttribute("src") || "")) {
      node.classList.add("reader-gaiji-arrow");
    }

    const parent = node.parentElement;
    const isOnlyContent = parent
      ? Array.from(parent.childNodes).every((child) => {
          return child === node || (child.nodeType === window.Node.TEXT_NODE && !child.textContent?.trim());
        })
      : false;
    node.classList.add(isOnlyContent ? "reader-gaiji-block" : "reader-gaiji-inline");
  }
}

const SCRIPT_URL_PATTERN = /^[\s\u0000-\u001f]*(?:javascript|vbscript):/i;

// EPUB HTML is third-party content: strip everything that can run script.
// The renderer CSP (index.html) blocks inline script as a second layer.
function stripActiveContent(root: DocumentFragment) {
  for (const node of root.querySelectorAll("script, base, meta")) {
    node.remove();
  }
  for (const node of root.querySelectorAll("*")) {
    for (const { name, value } of Array.from(node.attributes)) {
      if (name.toLowerCase().startsWith("on") || SCRIPT_URL_PATTERN.test(value)) {
        node.removeAttribute(name);
      }
    }
  }
}

export function rewriteReaderSectionHtml(bookId: string, section: ReaderDocumentSection) {
  const template = window.document.createElement("template");
  template.innerHTML = section.html;
  const { content } = template;
  stripActiveContent(content);

  rewriteAttribute(content, DIRECT_SRC_SELECTOR, "src", bookId, section.asset_base_path);
  rewriteAttribute(content, "img[srcset], source[srcset]", "srcset", bookId, section.asset_base_path, rewriteSrcset);
  classifyGaijiImages(content);
  rewriteAttribute(content, "video[poster]", "poster", bookId, section.asset_base_path);
  rewriteAttribute(content, "object[data]", "data", bookId, section.asset_base_path);

  for (const node of content.querySelectorAll<HTMLStyleElement>("style")) {
    node.textContent = rewriteStyleUrls(bookId, node.textContent || "", section.asset_base_path);
  }

  // <a> hrefs point at EPUB pages, not assets; they stay unrewritten and clicks on them are suppressed.
  for (const node of content.querySelectorAll<HTMLElement>("image, use, [xlink\\:href], [href]")) {
    const tagName = node.tagName.toLowerCase();
    if (tagName === "a" || tagName === "base") continue;
    const xlinkHref = node.getAttribute("xlink:href");
    if (xlinkHref) {
      const rewritten = rewriteAssetUrl(bookId, xlinkHref, section.asset_base_path);
      node.setAttribute("xlink:href", rewritten);
      node.setAttribute("href", rewritten);
    }
    const href = node.getAttribute("href");
    if (href) {
      const rewritten = rewriteAssetUrl(bookId, href, section.asset_base_path);
      node.setAttribute("href", rewritten);
      if (node.tagName.toLowerCase() === "image" || node.tagName.toLowerCase() === "use") {
        node.setAttribute("xlink:href", rewritten);
      }
    }
  }

  for (const node of content.querySelectorAll<HTMLElement>("[style]")) {
    const style = node.getAttribute("style");
    if (!style) continue;
    node.setAttribute("style", rewriteStyleUrls(bookId, style, section.asset_base_path));
  }

  return template.innerHTML;
}
