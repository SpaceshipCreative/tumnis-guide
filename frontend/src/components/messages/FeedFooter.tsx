import { Icon } from "../common/icons";
import { BUTTON_QUIET, ERROR_TEXT } from "../common/ui";

export function FeedFooter({
  feed,
  label,
}: {
  feed: {
    isFetching: boolean;
    isFetchNextPageError: boolean;
    hasNextPage: boolean;
    refetch: () => Promise<unknown>;
    fetchNextPage: () => Promise<unknown>;
  };
  label: "notes" | "messages";
}) {
  return (
    <>
      {feed.isFetchNextPageError && (
        <p role="alert" className={ERROR_TEXT}>
          Older {label} could not be loaded.
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2">
        <button
          type="button"
          className={`${BUTTON_QUIET} gap-1`}
          disabled={feed.isFetching}
          onClick={() => {
            void feed.refetch();
          }}
        >
          <Icon name="refresh" className="size-4" />
          Refresh
        </button>
        {feed.hasNextPage && (
          <button
            type="button"
            className={BUTTON_QUIET}
            disabled={feed.isFetching}
            onClick={() => {
              void feed.fetchNextPage();
            }}
          >
            Load older {label}
          </button>
        )}
      </div>
    </>
  );
}
