import { groupModelOptions } from "@/lib/models";
import type { ModelOption } from "@/types/api";

interface ModelOptionGroupsProps {
  options: readonly ModelOption[];
  /** Qualified ids to leave out, e.g. models already in a list. */
  exclude?: ReadonlySet<string>;
}

/** One `<optgroup>` per provider for a native model `<select>`: shows the model name, submits the qualified id. */
export function ModelOptionGroups({ options, exclude }: ModelOptionGroupsProps) {
  const groups = groupModelOptions(exclude ? options.filter((option) => !exclude.has(option.id)) : options);
  return (
    <>
      {groups.map((group) => (
        <optgroup key={group.provider} label={group.label}>
          {group.options.map((option) => (
            <option key={option.id} value={option.id}>
              {option.model}
            </option>
          ))}
        </optgroup>
      ))}
    </>
  );
}
