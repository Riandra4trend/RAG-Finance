import { CopyButton } from "@/components/ui/copy-button";

export function UserMessage({ content }: { content: string }) {
  return (
    <div className="group flex items-start justify-end gap-1">
      <CopyButton
        getText={() => content}
        label="Copy question"
        iconOnly
        successMessage="Question copied"
        className="mt-1 text-muted-foreground opacity-0 transition-opacity focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100"
      />
      {/* The selection color is inverted here: the default tint is invisible on a primary background. */}
      <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-xl rounded-br-sm bg-primary px-4 py-2.5 text-[0.95rem] leading-6 text-primary-foreground selection:bg-primary-foreground/90 selection:text-primary">
        <span className="sr-only select-none">You asked: </span>
        {content}
      </div>
    </div>
  );
}
