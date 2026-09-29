import { forwardRef, useId, type InputHTMLAttributes, type ReactNode } from "react";

import { cn } from "@/lib/utils";

type CheckboxProps = Omit<InputHTMLAttributes<HTMLInputElement>, "type"> & {
  label: ReactNode;
  description?: ReactNode;
};

/** Native checkbox with its label (the whole row is clickable) and an optional description. */
export const Checkbox = forwardRef<HTMLInputElement, CheckboxProps>(function Checkbox(
  { label, description, id, className, disabled, "aria-describedby": describedBy, ...props },
  ref,
) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const descriptionId = description ? `${inputId}-description` : undefined;
  const ariaDescribedBy = [describedBy, descriptionId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={cn("flex items-start gap-2", disabled && "opacity-60", className)}>
      <input
        ref={ref}
        id={inputId}
        type="checkbox"
        disabled={disabled}
        aria-describedby={ariaDescribedBy}
        className="focus-ring mt-0.5 size-4 shrink-0 rounded border-input accent-primary disabled:cursor-not-allowed"
        {...props}
      />
      <div className="min-w-0 text-sm">
        <label htmlFor={inputId} className={cn("font-medium text-foreground", !disabled && "cursor-pointer")}>
          {label}
        </label>
        {description ? (
          <p id={descriptionId} className="text-xs text-muted-foreground">
            {description}
          </p>
        ) : null}
      </div>
    </div>
  );
});
