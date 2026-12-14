// The capture button has its own space, so it never covers a task's actions.
import { useIsLaptop } from "../../lib/media";
import { QuickAddFab } from "../quickadd/QuickAddFab";
import { Icon } from "./icons";
import { NAV_ITEMS, type NavItem } from "./nav";
import { PrimaryLink } from "./PrimaryLink";

// Messages is always in the phone header. Keep the six bottom targets thumb-sized.
const BAR_ITEMS = NAV_ITEMS.filter((item) => item.to !== "/messages");

function destination(item: NavItem) {
  return (
    <PrimaryLink
      key={item.label}
      item={item}
      className="group flex min-h-16 min-w-0 flex-col items-center justify-center gap-0.5 text-[0.65rem] font-medium text-muted aria-[current=page]:font-semibold aria-[current=page]:text-accent sm:text-xs"
    >
      <span className="flex h-7 w-10 items-center justify-center rounded-full group-aria-[current=page]:bg-accent-soft">
        <Icon name={item.icon} />
      </span>
      {item.label}
    </PrimaryLink>
  );
}

export function BottomBar() {
  const laptop = useIsLaptop();
  if (laptop) return null;
  return (
    <nav
      aria-label="Primary"
      className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-[1.25fr_repeat(6,1fr)] border-t border-border bg-surface pb-[env(safe-area-inset-bottom)] max-[22.5rem]:tracking-tight min-[22.5rem]:grid-cols-[1.25fr_1fr_1fr_44px_1fr_1fr_1.1fr] min-[22.5rem]:px-1 md:hidden"
    >
      {BAR_ITEMS.slice(0, 3).map(destination)}
      <div className="grid">
        <QuickAddFab />
      </div>
      {BAR_ITEMS.slice(3).map(destination)}
    </nav>
  );
}
