export function UserMessage({ content }: { content: string }) {
  return (
    <div className="flex justify-end">
      <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-xl rounded-br-sm bg-primary px-4 py-2.5 text-[0.95rem] leading-6 text-primary-foreground">
        <span className="sr-only">You asked: </span>
        {content}
      </div>
    </div>
  );
}
