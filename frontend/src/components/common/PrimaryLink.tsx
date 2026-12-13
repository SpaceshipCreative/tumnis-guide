import { Link, useRouterState } from "@tanstack/react-router";
import type { ReactNode } from "react";

import type { NavItem } from "./nav";

// Settings links to Account but represents the entire Settings section.
export function PrimaryLink({
  item,
  children,
  className,
  title,
  onClick,
}: {
  item: NavItem;
  children: ReactNode;
  className: string;
  title?: string | undefined;
  onClick?: (() => void) | undefined;
}) {
  const inSettings = useRouterState({
    select: (s) => s.location.pathname.startsWith("/settings/"),
  });
  return (
    <Link
      to={item.to}
      {...(item.params ? { params: item.params } : {})}
      activeOptions={{ exact: item.to === "/", includeSearch: false }}
      aria-current={
        item.to === "/settings/$section" && inSettings ? "page" : undefined
      }
      title={title}
      onClick={onClick}
      className={className}
    >
      {children}
    </Link>
  );
}
