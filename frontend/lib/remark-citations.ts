import { splitCitationMarkers } from "@/lib/citations";

interface MdNode {
  type: string;
  value?: string;
  url?: string;
  children?: MdNode[];
}

const SKIP = new Set(["link", "linkReference", "code", "inlineCode", "definition", "html"]);
export const CITATION_HREF_PREFIX = "#cite-";

function transform(node: MdNode, valid: ReadonlySet<number>): void {
  if (!node.children || SKIP.has(node.type)) return;
  const next: MdNode[] = [];
  for (const child of node.children) {
    if (child.type === "text" && typeof child.value === "string" && child.value.includes("[")) {
      for (const segment of splitCitationMarkers(child.value)) {
        if (segment.type === "citation" && valid.has(segment.number)) {
          next.push({
            type: "link",
            url: `${CITATION_HREF_PREFIX}${segment.number}`,
            children: [{ type: "text", value: String(segment.number) }],
          });
        } else {
          const value = segment.type === "text" ? segment.value : `[${segment.number}]`;
          const previous = next[next.length - 1];
          if (previous?.type === "text" && typeof previous.value === "string") previous.value += value;
          else next.push({ type: "text", value });
        }
      }
    } else {
      transform(child, valid);
      next.push(child);
    }
  }
  node.children = next;
}

/** remark plugin: turn `[n]` markers that match a known citation number into citation links. */
export function remarkCitations(options: { numbers: ReadonlySet<number> }) {
  return (tree: MdNode) => transform(tree, options.numbers);
}
