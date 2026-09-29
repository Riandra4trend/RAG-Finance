"use client";

import { useMutation } from "@tanstack/react-query";
import { FileUp } from "lucide-react";
import { useRouter } from "next/navigation";
import { useId, useState, type DragEvent, type FormEvent } from "react";
import { toast } from "sonner";

import { Notice } from "@/components/admin/notice";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogClose, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { useConfig } from "@/hooks/use-api";
import { uploadDocument } from "@/lib/api/endpoints";
import { formatBytes } from "@/lib/format";
import { regulationStatus } from "@/lib/status";
import { buildUploadForm, OFFICIAL_URL_PATTERN, validateUploadFile, type UploadInput } from "@/lib/upload";
import { cn } from "@/lib/utils";
import type { AppConfig, RegulationStatus, UploadResponse } from "@/types/api";

const STATUSES: RegulationStatus[] = ["unknown", "active", "inactive", "revoked"];

interface UploadDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** An ingestion job is running: submitting now would leave the document pending. */
  disabled: boolean;
  onUploaded: (response: UploadResponse) => void;
}

export function UploadDialog({ open, onOpenChange, disabled, onUploaded }: UploadDialogProps) {
  const config = useConfig();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="Upload document"
        description="Add an official document the crawlers do not cover. It is parsed, chunked and embedded like crawled documents."
        className="max-w-2xl"
      >
        {config.isError ? (
          <ErrorState error={config.error} onRetry={() => void config.refetch()} title="Could not load upload settings" compact />
        ) : config.data ? (
          <UploadForm config={config.data} disabled={disabled} onUploaded={onUploaded} />
        ) : (
          <div className="space-y-3" aria-label="Loading upload settings">
            <Skeleton className="h-28" />
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

interface UploadFormProps {
  config: AppConfig;
  disabled: boolean;
  onUploaded: (response: UploadResponse) => void;
}

function UploadForm({ config, disabled, onUploaded }: UploadFormProps) {
  const router = useRouter();
  const id = useId();
  const ids = {
    file: `${id}-file`,
    fileHint: `${id}-file-hint`,
    fileError: `${id}-file-error`,
    domain: `${id}-domain`,
    title: `${id}-title`,
    number: `${id}-number`,
    type: `${id}-type`,
    issuer: `${id}-issuer`,
    url: `${id}-url`,
    urlError: `${id}-url-error`,
    status: `${id}-status`,
    effective: `${id}-effective`,
  };
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [domain, setDomain] = useState("");
  const [title, setTitle] = useState("");
  const [documentNumber, setDocumentNumber] = useState("");
  const [documentType, setDocumentType] = useState("");
  const [issuer, setIssuer] = useState("");
  const [officialUrl, setOfficialUrl] = useState("");
  const [officialCopy, setOfficialCopy] = useState(false);
  const [status, setStatus] = useState<RegulationStatus>("unknown");
  const [effectiveDate, setEffectiveDate] = useState("");

  const mutation = useMutation({
    mutationFn: (input: UploadInput) => uploadDocument(buildUploadForm(input)),
    onSuccess: (response) => {
      if (response.duplicate) {
        toast.info(response.message, {
          action: { label: "Open document", onClick: () => router.push(`/resources/${response.document_id}`) },
        });
      } else {
        toast.success(response.message);
      }
      onUploaded(response);
    },
  });

  const accept = config.allowed_upload_extensions.map((extension) => `.${extension}`).join(",");
  const fileError = file ? validateUploadFile(file, config) : submitted ? "Choose a file to upload." : null;
  const urlError =
    officialUrl.trim() && !OFFICIAL_URL_PATTERN.test(officialUrl.trim()) ? "The official URL must be an http(s) link." : null;
  const domainError = submitted && !domain ? "Select the knowledge domain." : null;

  const drop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    setDragging(false);
    const dropped = event.dataTransfer.files[0];
    if (dropped) setFile(dropped);
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (disabled || !file || validateUploadFile(file, config) || !domain || urlError) return;
    mutation.mutate({
      file,
      domain,
      title,
      document_number: documentNumber,
      document_type: documentType,
      issuer,
      official_url: officialUrl,
      is_official_copy: officialCopy,
      status,
      effective_date: effectiveDate,
    });
  };

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      {disabled ? (
        <Notice tone="warning">
          An ingestion job is running. Upload when it finishes, otherwise the document is stored but never processed.
        </Notice>
      ) : null}

      <div className="space-y-1.5">
        <input
          id={ids.file}
          type="file"
          accept={accept}
          className="peer sr-only"
          aria-describedby={[ids.fileHint, fileError ? ids.fileError : ""].filter(Boolean).join(" ")}
          aria-invalid={fileError ? true : undefined}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
        <label
          htmlFor={ids.file}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={drop}
          className={cn(
            "flex cursor-pointer flex-col items-center gap-1.5 rounded-lg border-2 border-dashed px-4 py-6 text-center text-sm transition-colors hover:bg-muted/40",
            "peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-background",
            dragging ? "border-primary bg-primary/5" : "border-input",
            fileError && "border-destructive/60",
          )}
        >
          <FileUp className="size-6 text-muted-foreground" aria-hidden="true" />
          {file ? (
            <span className="max-w-full break-all font-medium">
              {file.name} <span className="font-normal text-muted-foreground">({formatBytes(file.size)})</span>
            </span>
          ) : (
            <span className="font-medium">Drop a document here or click to choose a file</span>
          )}
          <span id={ids.fileHint} className="text-xs text-muted-foreground">
            {config.allowed_upload_extensions.map((extension) => extension.toUpperCase()).join(", ")} · up to{" "}
            {config.max_upload_mb} MB
          </span>
        </label>
        {fileError ? (
          <p id={ids.fileError} className="text-xs text-destructive">
            {fileError}
          </p>
        ) : null}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={ids.domain}>Domain</Label>
          <Select
            id={ids.domain}
            value={domain}
            onChange={(event) => setDomain(event.target.value)}
            required
            aria-invalid={domainError ? true : undefined}
          >
            <option value="" disabled>
              Select a domain
            </option>
            {config.domains.map((item) => (
              <option key={item.key} value={item.key}>
                {item.label}
              </option>
            ))}
          </Select>
          {domainError ? <p className="text-xs text-destructive">{domainError}</p> : null}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={ids.status}>Legal status</Label>
          <Select id={ids.status} value={status} onChange={(event) => setStatus(event.target.value as RegulationStatus)}>
            {STATUSES.map((value) => (
              <option key={value} value={value}>
                {regulationStatus(value).label}
              </option>
            ))}
          </Select>
        </div>
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor={ids.title}>Title</Label>
          <Input
            id={ids.title}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            maxLength={500}
            placeholder="Defaults to the file name"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={ids.number}>Document number</Label>
          <Input
            id={ids.number}
            value={documentNumber}
            onChange={(event) => setDocumentNumber(event.target.value)}
            maxLength={255}
            placeholder="e.g. PMK 168 Tahun 2023"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={ids.type}>Document type</Label>
          <Input
            id={ids.type}
            value={documentType}
            onChange={(event) => setDocumentType(event.target.value)}
            maxLength={64}
            placeholder="e.g. PMK, POJK, SEBI"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={ids.issuer}>Issuer</Label>
          <Input
            id={ids.issuer}
            value={issuer}
            onChange={(event) => setIssuer(event.target.value)}
            maxLength={255}
            placeholder="e.g. Menteri Keuangan"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={ids.effective}>Effective date</Label>
          <Input id={ids.effective} type="date" value={effectiveDate} onChange={(event) => setEffectiveDate(event.target.value)} />
        </div>
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor={ids.url}>Official URL</Label>
          <Input
            id={ids.url}
            type="url"
            inputMode="url"
            value={officialUrl}
            onChange={(event) => setOfficialUrl(event.target.value)}
            maxLength={2000}
            placeholder="https://"
            aria-invalid={urlError ? true : undefined}
            aria-describedby={urlError ? ids.urlError : undefined}
          />
          {urlError ? (
            <p id={ids.urlError} className="text-xs text-destructive">
              {urlError}
            </p>
          ) : null}
        </div>
      </div>

      <Checkbox
        label="Official copy"
        description="The file is an authentic copy published by the regulator; it ranks like an official source."
        checked={officialCopy}
        onChange={(event) => setOfficialCopy(event.target.checked)}
      />

      {mutation.isError ? <ErrorState error={mutation.error} compact /> : null}

      <DialogFooter>
        <DialogClose asChild>
          <Button variant="outline">Cancel</Button>
        </DialogClose>
        <Button type="submit" disabled={disabled || mutation.isPending}>
          {mutation.isPending ? "Uploading…" : "Upload"}
        </Button>
      </DialogFooter>
    </form>
  );
}
