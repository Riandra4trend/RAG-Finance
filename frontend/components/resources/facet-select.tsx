"use client";

import { useId } from "react";

import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { formatNumber } from "@/lib/format";
import type { FacetValue } from "@/types/api";

interface FacetSelectProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: FacetValue[];
  allLabel?: string;
  showCounts?: boolean;
}

export function FacetSelect({ label, value, onChange, options, allLabel = "All", showCounts = true }: FacetSelectProps) {
  const id = useId();
  return (
    <div className="min-w-0 space-y-1">
      <Label htmlFor={id} className="text-xs text-muted-foreground">
        {label}
      </Label>
      <Select id={id} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">{allLabel}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
            {showCounts ? ` (${formatNumber(option.count)})` : ""}
          </option>
        ))}
      </Select>
    </div>
  );
}
