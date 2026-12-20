"use client";

import { Copy } from "lucide-react";
import { common, createLowlight } from "lowlight";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";

const languages = createLowlight(common);
type Token = ReturnType<typeof languages.highlight>["children"][number];

function tokenNode(node: Token, index: number): ReactNode {
  if (node.type === "text") return node.value;
  if (node.type === "element") {
    const names = node.properties.className;
    return <span key={index} className={Array.isArray(names) ? names.join(" ") : undefined}>
      {node.children.map(tokenNode)}
    </span>;
  }
  return null;
}

export default function CodeBlock({ language, code, copy }: {
  language: string; code: string; copy: (text: string) => void;
}) {
  const highlighted = code.length <= 12_000 && /^[\w+-]{1,28}$/.test(language) && languages.registered(language)
    ? languages.highlight(language, code).children.map(tokenNode) : code;
  return <div className="code-block">
    <div className="code-heading"><span>{language || "Code"}</span>
      <Button size="sm" type="button" variant="ghost" onClick={() => copy(code)}><Copy size={13} /> Copy code</Button>
    </div>
    <pre tabIndex={0}><code>{highlighted}</code></pre>
  </div>;
}
