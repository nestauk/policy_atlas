/**
 * "Your profile": the reader's name and, where the onboarding element is on,
 * the onboarding answers (in-app feedback, element F).
 *
 * Opened from the account menu. There is no settings page in the app, so the
 * profile has a page of its own at `/profile`.
 */
import { useId, useState, type FormEvent } from "react";

import { useProfile } from "../../api/feedback";
import { useRenameMe } from "../../api/mutations";
import { useMe } from "../../api/queries";
import { feedbackEnabled } from "../../lib/feedback";
import { useDocumentTitle } from "../../lib/title";
import { Button } from "../../ui/brand/Button";
import { Card } from "../../ui/brand/Card";
import { ERROR_CLASS, FIELD_CLASS, ProfileForm, QUESTION_CLASS, TEXT_MAX } from "./ProfileForm";

/** The page at `/profile`. The onboarding answers show only where that element is on. */
export function ProfileView() {
  useDocumentTitle("Your profile");
  const profile = useProfile(feedbackEnabled("onboarding"));
  const me = useMe();
  const [saved, setSaved] = useState(false);
  return (
    <main className="mx-auto w-full max-w-2xl px-4 py-10">
      <Card className="p-6 md:p-8">
        <h1 className="mb-8 text-title font-extrabold text-navy">Your profile</h1>
        {me.data !== undefined && <NameForm name={me.data.display_name} />}
        {profile.data !== undefined && (
          // Keyed on the stored answers, so the form refills after a save.
          <div className="mt-8 border-t border-line pt-8">
            <ProfileForm
              key={JSON.stringify(profile.data)}
              profile={profile.data}
              submitLabel="Save"
              onSaved={() => setSaved(true)}
            />
          </div>
        )}
        {profile.isError && (
          <p role="alert" className="text-body text-red">
            We could not load your profile. Reload the page.
          </p>
        )}
        <p role="status" className="mt-4 text-meta text-grey">
          {saved ? "Saved." : ""}
        </p>
      </Card>
    </main>
  );
}

/**
 * The reader's own name, with a Save of its own: the name belongs to the
 * account, not to the onboarding answers below it.
 *
 * Args:
 *   name: The stored name.
 */
function NameForm({ name }: { name: string }) {
  const id = useId();
  const rename = useRenameMe();
  const [value, setValue] = useState(name);
  const trimmed = value.trim();
  const problem =
    trimmed === "" ? "Enter your name." : trimmed.includes("@") ? "Enter a name, not an email address." : undefined;
  const [attempted, setAttempted] = useState(false);
  // An unchanged name is already saved: say so without a request.
  const [unchangedSaved, setUnchangedSaved] = useState(false);
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    setAttempted(true);
    if (problem !== undefined) return;
    if (trimmed === name) setUnchangedSaved(true);
    else rename.mutate(trimmed);
  };
  // The server refuses hidden characters and names with no letter or number.
  const refused = (rename.error as { status?: number } | null)?.status === 422;
  const shownProblem = attempted && problem !== undefined;
  const errorId = `${id}-error`;
  return (
    <form onSubmit={onSubmit} noValidate>
      <label htmlFor={id} className={`block ${QUESTION_CLASS}`}>
        Your name
      </label>
      <div className="mt-3 flex flex-wrap items-start gap-3">
        <input
          id={id}
          type="text"
          value={value}
          maxLength={TEXT_MAX}
          autoComplete="name"
          aria-invalid={shownProblem || rename.isError}
          aria-describedby={shownProblem || rename.isError ? errorId : `${id}-status`}
          onChange={(event) => {
            setValue(event.target.value);
            setUnchangedSaved(false);
            rename.reset();
          }}
          className={`${FIELD_CLASS} min-w-0 flex-1`}
        />
        <Button type="submit" variant="outline" disabled={rename.isPending} className="min-h-11">
          Save name
        </Button>
      </div>
      {(shownProblem || rename.isError) && (
        <p id={errorId} role="alert" className={ERROR_CLASS}>
          {shownProblem
            ? problem
            : refused
              ? "Use a name with letters or numbers, and no hidden characters."
              : "We could not save your name. Try again."}
        </p>
      )}
      <p id={`${id}-status`} role="status" className="mt-2 text-meta text-grey">
        {rename.isSuccess || unchangedSaved ? "Name saved." : ""}
      </p>
    </form>
  );
}
