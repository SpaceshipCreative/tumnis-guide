import { badge } from "../common/ui";
import { formatDay } from "../dashboard/format";

export function DueDate({ day, today }: { day: string | null; today: string }) {
  if (!day) return <span className={badge("neutral")}>No date</span>;
  const label = day.slice(0, 4) === today.slice(0, 4) ? formatDay(day) : day;
  return (
    <time
      dateTime={day}
      className={badge(
        day < today ? "danger" : day === today ? "warning" : "neutral",
      )}
    >
      {day < today ? `Overdue · ${label}` : day === today ? "Due today" : label}
    </time>
  );
}
