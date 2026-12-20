"use client";

import { Copy, FileText } from "lucide-react";
import dynamic from "next/dynamic";
import { Children, isValidElement, memo } from "react";
import Markdown from "react-markdown";
import { Button } from "@/components/ui/button";

const CodeBlock = dynamic(() => import("@/features/chat/code-block"));
export type Citation = {
  source_id: string; document_id: string; chunk_id: string;
  filename: string; page_number: number | null; excerpt: string;
};
export type Message = { id: string; role: string; content: string; chat_mode?: string; sources?: Citation[] };

function externalLink(value: string) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password ? url.href : "";
  } catch { return ""; }
}

export const MessageCard = memo(function MessageCard({ message, copy }: { message: Message; copy: (text: string) => void }) {
  const assistant = message.role === "assistant";
  return <article className={`chat-message ${assistant ? "assistant-message" : "user-message"}`}>
    <div className="flex items-center justify-between gap-3">
      <h2 className="flex flex-wrap items-center gap-2 text-sm font-semibold">
        {assistant ? "DeskBuddy" : "You"}
        {assistant && message.chat_mode && <span className="status status-neutral">{message.chat_mode}</span>}
      </h2>
      {assistant && <Button type="button" size="sm" variant="ghost" onClick={() => copy(message.content)} aria-label="Copy response"><Copy size={14} /></Button>}
    </div>
    {assistant ? <div className="message-markdown">
      <Markdown skipHtml disallowedElements={["img"]} urlTransform={externalLink} components={{
        a: ({ href, children }) => href ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a> : <span>{children}</span>,
        pre: ({ children }) => {
          const child = Children.toArray(children)[0];
          if (!isValidElement<{ className?: string; children?: unknown }>(child) || typeof child.props.children !== "string")
            return <pre>{children}</pre>;
          const language = child.props.className?.match(/^language-([\w+-]{1,28})$/)?.[1] ?? "";
          return <CodeBlock language={language} code={child.props.children.replace(/\n$/, "")} copy={copy} />;
        },
      }}>{message.content}</Markdown>
    </div> : <p className="whitespace-pre-wrap">{message.content}</p>}
    {!!message.sources?.length && <ul className="chat-sources" aria-label="Sources">
      {message.sources.map((source) => <li key={source.chunk_id}><details>
        <summary><FileText size={13} aria-hidden /> <span>{source.source_id} · {source.filename}{source.page_number !== null && ` · p. ${source.page_number}`}</span></summary>
        <p>{source.excerpt}</p>
      </details></li>)}
    </ul>}
  </article>;
});
