/*
 * The one date formatter (consolidation batch B). Every place that
 * shows a date names one of three forms:
 *
 *   short  "5 Nov" within the current year, "12 Oct 2025" otherwise (the lists)
 *   long   "6 November 2026" (the report's date line)
 *   time   "09:02" (History's rows)
 *
 * One fixed form for every reader rather than the browser's locale
 * ("11/5/2026" and "05/11/2026" are different days to two colleagues), and
 * never relative ("2 days ago" goes stale under an open tab and in a pasted
 * screenshot). The month and day names are fixed
 * here, so no locale can turn "Sep" into "Sept". Times are the reader's
 * local time, on the 24-hour clock.
 */

/** The three forms a date takes on screen. */
export type DateForm = "short" | "long" | "time";

const MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTHS_LONG = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];
const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

/**
 * A date in one of its three forms.
 *
 * Args:
 *   value: An ISO 8601 timestamp, or a `Date`.
 *   form: `short` ("5 Nov", "12 Oct 2025"), `long` ("6 November 2026") or
 *     `time` ("09:02").
 *   options: `now`, the current time for the short form's year comparison
 *     (a parameter so tests need no clock); `weekday`, the long form led by
 *     its day ("Tuesday 3 November 2026", History's day headings).
 *
 * Returns:
 *   The date in the reader's local time zone, or "" for an unreadable value.
 */
export function formatDate(
  value: string | Date,
  form: DateForm,
  options: { now?: Date; weekday?: boolean } = {},
): string {
  const date = typeof value === "string" ? new Date(value) : value;
  if (Number.isNaN(date.getTime())) return "";
  if (form === "time") {
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
  if (form === "long") {
    const day = `${date.getDate()} ${MONTHS_LONG[date.getMonth()]} ${date.getFullYear()}`;
    return options.weekday === true ? `${WEEKDAYS[date.getDay()]} ${day}` : day;
  }
  const now = options.now ?? new Date();
  const dayMonth = `${date.getDate()} ${MONTHS_SHORT[date.getMonth()]}`;
  return date.getFullYear() === now.getFullYear() ? dayMonth : `${dayMonth} ${date.getFullYear()}`;
}

const STORED_DATE = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/;

/**
 * A stored date that may name only a year or a month (the baseline's
 * measures: `YYYY`, `YYYY-MM` or `YYYY-MM-DD`), in words: "2018",
 * "April 2018", "6 April 2018". It is a calendar date, not a moment, so no
 * time zone moves it.
 *
 * Args:
 *   value: The stored date.
 *
 * Returns:
 *   The date in words, or the value as it came when it is not one of the
 *   three forms.
 */
export function formatPartialDate(value: string): string {
  const match = STORED_DATE.exec(value.trim());
  if (match === null) return value;
  const [, year, month, day] = match;
  const monthName = month === undefined ? undefined : MONTHS_LONG[Number(month) - 1];
  if (month !== undefined && monthName === undefined) return value;
  if (monthName === undefined) return year;
  return day === undefined ? `${monthName} ${year}` : `${Number(day)} ${monthName} ${year}`;
}

/**
 * What a reader typed for such a date, as it is stored: a year ("2018"), a
 * month and year ("April 2018", "Apr 2018") or a full date ("6 April 2018"),
 * or one of the stored forms as written.
 *
 * Args:
 *   text: The reader's words.
 *
 * Returns:
 *   `YYYY`, `YYYY-MM` or `YYYY-MM-DD`, or null when the words are none of
 *   these.
 */
export function parsePartialDate(text: string): string | null {
  const words = text.trim().replace(/\s+/g, " ");
  const stored = STORED_DATE.exec(words);
  const named = /^(?:(\d{1,2}) )?([A-Za-z]{3,}) (\d{4})$/.exec(words);
  let year: string;
  let monthIndex: number | undefined;
  let day: string | undefined;
  if (stored !== null) {
    [, year] = stored;
    monthIndex = stored[2] === undefined ? undefined : Number(stored[2]) - 1;
    day = stored[3];
  } else if (named !== null) {
    [, day, , year] = named;
    monthIndex = MONTHS_LONG.findIndex((month) => month.toLowerCase().startsWith(named[2].toLowerCase()));
  } else {
    return null;
  }
  if (monthIndex === undefined) return year;
  if (monthIndex < 0 || monthIndex > 11) return null;
  const month = String(monthIndex + 1).padStart(2, "0");
  if (day === undefined) return `${year}-${month}`;
  // A day the month does not have rolls into the next month: refuse it.
  if (Number(day) < 1 || new Date(Number(year), monthIndex, Number(day)).getMonth() !== monthIndex) return null;
  return `${year}-${month}-${day.padStart(2, "0")}`;
}
