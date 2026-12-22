import * as React from "react"
import { cn } from "@/lib/utils"
import { ChevronDownIcon } from "lucide-react"
import { Popover } from "radix-ui"
import { useT } from "@/ui/i18n"

/**
 * A select whose list can be searched. The native `<select>` stays the control: it holds the value,
 * takes the label, takes part in form validation and fires `onChange`. Only its list is replaced.
 */

function NativeSelect({
  className,
  size = "default",
  onKeyDown,
  ...props
}: Omit<React.ComponentProps<"select">, "size" | "ref"> & { size?: "sm" | "default" }) {
  const select = React.useRef<HTMLSelectElement>(null)
  // What was typed to open the list; undefined while it is closed.
  const [panel, setPanel] = React.useState<Panel>()
  const close = () => setPanel(undefined)
  const read = (typed: string): Panel | undefined => {
    const element = select.current
    if (!element || element.matches(":disabled")) return undefined
    return {
      typed,
      name: element.getAttribute("aria-label") ?? element.labels?.[0]?.firstChild?.textContent ?? undefined,
      selected: element.selectedIndex,
      choices: choicesOf(element),
    }
  }
  const open = (typed = "") => setPanel(read(typed))
  const choose = (index: number) => {
    const element = select.current
    if (element && element.selectedIndex !== index) {
      element.selectedIndex = index
      element.dispatchEvent(new Event("change", { bubbles: true }))
    }
    close()
  }
  // A late answer may change the options while the list is open.
  const shown = panel !== undefined
  React.useEffect(() => {
    const element = select.current
    if (!shown || !element) return
    const observer = new MutationObserver(() =>
      setPanel((old) => old && { ...old, selected: element.selectedIndex, choices: choicesOf(element) })
    )
    observer.observe(element, { childList: true, subtree: true, characterData: true, attributes: true })
    return () => observer.disconnect()
  }, [shown])
  return (
    <Popover.Root modal open={shown} onOpenChange={(next) => !next && close()}>
    <Popover.Anchor asChild>
    <div
      className="group/native-select relative min-w-0 has-[select:disabled]:opacity-50"
      data-slot="native-select-wrapper"
    >
      <select
        ref={select}
        onKeyDown={(event) => {
          onKeyDown?.(event)
          if (event.defaultPrevented || event.ctrlKey || event.metaKey) return
          const typed = event.key.length === 1 && event.key !== " " && !event.altKey
          if (!typed && !["Enter", " ", "ArrowDown", "ArrowUp"].includes(event.key)) return
          event.preventDefault()
          open(typed ? event.key : "")
        }}
        data-slot="native-select"
        data-size={size}
        className={cn(
          "min-h-11 w-full min-w-0 appearance-none rounded-md border border-input bg-muted/50 px-3 py-2 pr-9 text-base shadow-xs transition-[color,box-shadow] outline-none selection:bg-primary selection:text-primary-foreground placeholder:text-muted-foreground disabled:pointer-events-none disabled:cursor-not-allowed data-[size=sm]:py-1",
          "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50",
          "aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40",
          className
        )}
        {...props}
      />
      {/* Takes the click or tap, so the browser's own list does not open. */}
      <span
        aria-hidden="true"
        data-slot="native-select-opener"
        className="absolute inset-0 cursor-pointer"
        onClick={(event) => {
          event.preventDefault()
          select.current?.focus()
          open()
        }}
      />
      <ChevronDownIcon
        className="pointer-events-none absolute top-1/2 right-3.5 size-4 -translate-y-1/2 text-muted-foreground opacity-50 select-none"
        aria-hidden="true"
        data-slot="native-select-icon"
      />
    </div>
    </Popover.Anchor>
    <Popover.Portal>
      <Popover.Content
        align="start"
        sideOffset={4}
        collisionPadding={8}
        className="z-50 flex max-h-[min(22rem,var(--radix-popover-content-available-height))] w-[max(16rem,var(--radix-popover-trigger-width))] max-w-[calc(100vw-1rem)] flex-col rounded-md border border-input bg-popover text-popover-foreground shadow-md"
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          select.current?.focus()
        }}
      >
        {panel && <OptionSearch {...panel} choose={choose} close={close} />}
      </Popover.Content>
    </Popover.Portal>
    </Popover.Root>
  )
}

type Choice = { index: number; label: string; value: string; disabled: boolean; group?: string }
type Panel = { typed: string; name?: string; selected: number; choices: Choice[] }

function choicesOf(select: HTMLSelectElement): Choice[] {
  return Array.from(select.options, (option) => {
    const group = option.parentElement instanceof HTMLOptGroupElement ? option.parentElement : null
    return {
      index: option.index,
      label: option.text,
      value: option.value,
      disabled: option.disabled || Boolean(group?.disabled),
      group: group?.label,
    }
  })
}

function OptionSearch({
  typed,
  name,
  selected,
  choices,
  choose,
  close,
}: Panel & { choose: (index: number) => void; close: () => void }) {
  const t = useT()
  const id = React.useId()
  const [search, setSearch] = React.useState(typed)
  const [active, setActive] = React.useState<number>()

  const needle = search.trim().toLocaleLowerCase()
  const found = choices.filter((choice) =>
    `${choice.label} ${choice.value} ${choice.group ?? ""}`.toLocaleLowerCase().includes(needle),
  )
  const usable = found.filter((choice) => !choice.disabled)
  // The chosen option is the starting point, or the first match once the person searches.
  const current =
    usable.find((choice) => choice.index === active) ??
    (needle ? undefined : usable.find((choice) => choice.index === selected)) ??
    usable[0]

  React.useEffect(() => {
    if (current) document.getElementById(`${id}-${current.index}`)?.scrollIntoView?.({ block: "nearest" })
  }, [current, id])

  return (
    <>
      <input
        role="combobox"
        autoFocus
        autoComplete="off"
        spellCheck={false}
        aria-expanded="true"
        aria-controls={`${id}-list`}
        aria-activedescendant={current ? `${id}-${current.index}` : undefined}
        aria-label={name ? t("Cari pilihan {name}", { name }) : t("Cari pilihan")}
        placeholder={t("Cari pilihan")}
        className="min-h-11 w-full shrink-0 border-b border-input bg-transparent px-3 text-base outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:ring-inset"
        value={search}
        onChange={(event) => {
          setSearch(event.target.value)
          setActive(undefined)
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault()
            if (current) choose(current.index)
          } else if (event.key === "Tab") {
            close()
          } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault()
            const at = current ? usable.indexOf(current) : -1
            const next = usable[at + (event.key === "ArrowDown" ? 1 : -1)]
            if (next) setActive(next.index)
          }
        }}
      />
      <ul id={`${id}-list`} role="listbox" aria-label={name} className="m-0 min-h-0 list-none overflow-y-auto p-1">
        {found.map((choice) => (
          <li
            key={choice.index}
            id={`${id}-${choice.index}`}
            role="option"
            aria-selected={choice.index === selected}
            aria-disabled={choice.disabled || undefined}
            className={cn(
              "flex min-h-11 cursor-pointer items-center justify-between gap-3 rounded-sm px-3 py-2 break-words aria-selected:font-bold aria-disabled:cursor-not-allowed aria-disabled:opacity-50",
              choice === current && "bg-accent text-accent-foreground"
            )}
            onClick={() => !choice.disabled && choose(choice.index)}
          >
            <span className="min-w-0">
              {choice.group && <span className="block text-sm text-muted-foreground">{choice.group}</span>}
              {choice.label}
            </span>
            {choice.index === selected && <span aria-hidden="true">✓</span>}
          </li>
        ))}
      </ul>
      {!found.length && (
        <p className="m-0 px-3 py-3 text-muted-foreground" role="status">
          {t("Tidak ada pilihan yang cocok.")}
        </p>
      )}
    </>
  )
}

function NativeSelectOption({
  className,
  ...props
}: React.ComponentProps<"option">) {
  return (
    <option
      data-slot="native-select-option"
      className={cn("bg-[Canvas] text-[CanvasText]", className)}
      {...props}
    />
  )
}

function NativeSelectOptGroup({
  className,
  ...props
}: React.ComponentProps<"optgroup">) {
  return (
    <optgroup
      data-slot="native-select-optgroup"
      className={cn("bg-[Canvas] text-[CanvasText]", className)}
      {...props}
    />
  )
}

export { NativeSelect, NativeSelectOptGroup, NativeSelectOption }
