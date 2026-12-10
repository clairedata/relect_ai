"use client";

import { useMemo } from "react";
import { computeWordDiff } from "@/lib/diff";

interface DiffViewerProps {
  before: string;
  after: string;
  /** "both": deletions + insertions inline; "before": highlight removed words only; "after": highlight inserted words only. */
  mode?: "both" | "before" | "after";
}

export function DiffViewer({ before, after, mode = "both" }: DiffViewerProps) {
  const segments = useMemo(() => computeWordDiff(before, after), [before, after]);

  if (before === after) {
    return <span>{mode === "before" ? before : after}</span>;
  }

  return (
    <span className="leading-relaxed">
      {segments.map((seg, idx) => {
        if (seg.type === "equal") return <span key={idx}>{seg.text}</span>;
        if (seg.type === "removed") {
          if (mode === "after") return null;
          return (
            <del
              key={idx}
              className="rounded-sm bg-red-100 px-0.5 text-red-800 decoration-red-400"
            >
              {seg.text}
            </del>
          );
        }
        if (mode === "before") return null;
        return (
          <ins key={idx} className="rounded-sm bg-emerald-100 px-0.5 text-emerald-900 no-underline">
            {seg.text}
          </ins>
        );
      })}
    </span>
  );
}
