"use client";

import { useMemo } from "react";
import { computeWordDiff } from "@/lib/diff";

interface DiffViewerProps {
  before: string;
  after: string;
  /** "both" shows deletions+insertions inline; "before" highlights only existing faults; "after" highlights only AI additions/fixes. */
  mode?: "both" | "before" | "after";
}

export function DiffViewer({ before, after, mode = "both" }: DiffViewerProps) {
  const segments = useMemo(() => computeWordDiff(before, after), [before, after]);

  if (before === after) {
    return <span className="text-zinc-200">{after}</span>;
  }

  return (
    <span className="leading-relaxed">
      {segments.map((seg, idx) => {
        if (seg.type === "equal") {
          return <span key={idx}>{seg.text}</span>;
        }
        if (seg.type === "removed") {
          if (mode === "after") return null;
          return (
            <del
              key={idx}
              className={
                mode === "before"
                  ? "rounded bg-orange-500/25 px-1 py-0.5 font-medium text-orange-200 no-underline ring-1 ring-orange-400/40"
                  : "mx-0.5 rounded bg-rose-500/25 px-1 py-0.5 text-rose-200 line-through decoration-rose-400"
              }
            >
              {seg.text}
            </del>
          );
        }
        if (mode === "before") return null;
        return (
          <ins
            key={idx}
            className="rounded bg-emerald-500/25 px-1 py-0.5 font-semibold text-emerald-200 no-underline ring-1 ring-emerald-400/40"
          >
            {seg.text}
          </ins>
        );
      })}
    </span>
  );
}
