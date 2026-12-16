import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import LegacyNameSelector from "../auth/LegacyNameSelector";
import { useLegacyPlayers } from "../../hooks/useLegacyPlayers";
import { usePlayerProfile } from "../../hooks/usePlayerProfile";
import { useAccessToken } from "../../hooks/useAccessToken";
import { useFeatureFlags } from "../../hooks/useFeatureFlags";
import { apiFetch, readApiError } from "../../api/http";
import { postMyRound } from "../../services/rounds";
import { localISODate } from "../../utils/dates";
import { downscaleToBase64, preprocessScorecardImage } from "../../utils/scorecardImage";
import { buildScanWarning } from "../../utils/postRoundScanCheck";

const todayLocalDate = () => localISODate();

// iOS Smart Punctuation turns "--" into an em dash, and a long-press on the
// hyphen key offers an en dash; pasted values may carry a Unicode minus.
// Map them all to an ASCII hyphen so "−3" posts as -3 instead of failing validation.
export const normalizeMinus = (value) => value.replace(/[−–—]/g, "-");

// Wolf Goat Pig is played in groups of 4, 5, or 6: you plus up to 5 others.
export const MAX_OTHER_PLAYERS = 5;
// Admins posting on behalf of a group select the whole group: 2-6 players.
export const MAX_GROUP_PLAYERS = 6;

export const GroupPicker = ({ players, currentName, selectedNames, onChange, wholeGroup = false }) => {
  const maxSelect = wholeGroup ? MAX_GROUP_PLAYERS : MAX_OTHER_PLAYERS;
  const availablePlayers = useMemo(
    () => players.filter((name) => name && (wholeGroup || name !== currentName)),
    [players, currentName, wholeGroup],
  );

  const togglePlayer = (name) => {
    if (selectedNames.includes(name)) {
      onChange(selectedNames.filter((selectedName) => selectedName !== name));
      return;
    }

    if (selectedNames.length < maxSelect) {
      onChange([...selectedNames, name]);
    }
  };

  return (
    <div className="pr-foursome-picker">
      <div className="pr-selected-foursome">
        {selectedNames.length ? (
          selectedNames.map((name) => (
            <button type="button" key={name} onClick={() => togglePlayer(name)}>
              {name} ×
            </button>
          ))
        ) : (
          <span className="pr-muted">
            {wholeGroup
              ? "Select the 2-6 members who played."
              : "Select 1-5 other members who played with you."}
          </span>
        )}
      </div>
      <div className="pr-player-grid" role="group" aria-label="Group members">
        {availablePlayers.map((name) => {
          const selected = selectedNames.includes(name);
          return (
            <button
              type="button"
              key={name}
              className={selected ? "selected" : ""}
              onClick={() => togglePlayer(name)}
              disabled={!selected && selectedNames.length >= maxSelect}
            >
              {name}
            </button>
          );
        })}
      </div>
    </div>
  );
};

/**
 * Self-contained "post a Wolf-Goat-Pig round result" form.
 *
 * Handles legacy-name linking, foursome selection, and — critically — recovers
 * from the "Missing Refresh Token" auth error: submission uses a resilient token
 * getter, and if auth still can't be recovered the user gets an explicit
 * "Try again" / "Sign in again" choice instead of a dead-end error.
 *
 * @param {object} props
 * @param {() => void} [props.onPosted] - called after a round is posted (refresh lists)
 * @param {boolean} [props.compact] - tighter layout for embedding (e.g. home page)
 */
const PostRoundForm = ({ onPosted, compact = false }) => {
  const { getToken, reauthenticate, isRecoverableAuthError } = useAccessToken();
  const {
    profile,
    loading: profileLoading,
    error: profileError,
    updateLegacyName,
    isAdmin,
  } = usePlayerProfile();
  const { players, loading: rosterLoading, error: rosterError } = useLegacyPlayers();
  const features = useFeatureFlags();

  const [form, setForm] = useState({
    date: todayLocalDate(),
    scores: {},
    location: "",
    group: "",
    duration: "",
    foursome: [],
  });
  const [submitState, setSubmitState] = useState({
    loading: false,
    error: "",
    success: "",
    canRetry: false,
    needsReauth: false,
  });
  const [showLinkFlow, setShowLinkFlow] = useState(false);
  const [onBehalf, setOnBehalf] = useState(false);
  const request = useRef(null);
  const [roundLink, setRoundLink] = useState('');
  const photoInputRef = useRef(null);
  const photoPreviewRef = useRef(null);
  const [photoFile, setPhotoFile] = useState(null);
  const [photoPreview, setPhotoPreview] = useState("");
  const [photoBase64, setPhotoBase64] = useState(null);
  const [scanWarning, setScanWarning] = useState(null);
  const [scanWarningDismissed, setScanWarningDismissed] = useState(false);
  const [scanStatus, setScanStatus] = useState(""); // '', 'checking', 'done', 'failed'

  const legacyName = profile?.legacy_name || "";

  const clearPhoto = useCallback(() => {
    if (photoPreviewRef.current) {
      URL.revokeObjectURL(photoPreviewRef.current);
      photoPreviewRef.current = null;
    }
    setPhotoFile(null);
    setPhotoPreview("");
    setPhotoBase64(null);
    setScanWarning(null);
    setScanWarningDismissed(false);
    setScanStatus("");
    if (photoInputRef.current) photoInputRef.current.value = "";
  }, []);

  useEffect(() => () => {
    if (photoPreviewRef.current) URL.revokeObjectURL(photoPreviewRef.current);
  }, []);

  const runScanCheck = useCallback(async (file, typedScores) => {
    if (!features.scorecard_scan) {
      setScanStatus("");
      return;
    }
    setScanStatus("checking");
    setScanWarning(null);
    setScanWarningDismissed(false);
    try {
      const prepped = await preprocessScorecardImage(file);
      const formData = new FormData();
      formData.append("file", prepped);
      const names = Object.keys(typedScores || {}).filter(Boolean);
      if (names.length) formData.append("players", JSON.stringify(names));
      const res = await apiFetch("/scorecard/scan", { method: "POST", body: formData });
      if (!res.ok) {
        const parsed = await readApiError(res, `Scan failed (${res.status})`);
        throw new Error(parsed.message);
      }
      const data = await res.json();
      const warning = buildScanWarning(typedScores, data);
      if (warning.lines.length) setScanWarning(warning);
      setScanStatus("done");
    } catch {
      // Non-blocking: user can still submit with the photo.
      setScanStatus("failed");
      setScanWarning(null);
    }
  }, [features.scorecard_scan]);

  const handlePhotoChange = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (photoPreviewRef.current) URL.revokeObjectURL(photoPreviewRef.current);
    const url = URL.createObjectURL(file);
    photoPreviewRef.current = url;
    setPhotoFile(file);
    setPhotoPreview(url);
    setPhotoBase64(null);
    setScanWarning(null);
    setScanWarningDismissed(false);
    downscaleToBase64(file, 1200).then((b64) => setPhotoBase64(b64)).catch(() => setPhotoBase64(null));
    const members = onBehalf ? form.foursome : [legacyName, ...form.foursome];
    const typed = Object.fromEntries(
      members.filter(Boolean).map((name) => [name, form.scores[name]]),
    );
    runScanCheck(file, typed);
  };

  const updateForm = (field, value) => {
    setForm((current) => ({ ...current, [field]: value }));
  };

  const toggleOnBehalf = (checked) => {
    setOnBehalf(checked);
    // Back in normal mode the admin's own name is implied, not picked.
    if (!checked && legacyName) {
      setForm((current) => ({
        ...current,
        foursome: current.foursome.filter((name) => name !== legacyName),
      }));
    }
  };

  const submitRound = useCallback(async () => {
    setSubmitState({ loading: true, error: "", success: "", canRetry: false, needsReauth: false });
    setShowLinkFlow(false);

    const minGroup = onBehalf ? 2 : 1;
    const maxGroup = onBehalf ? MAX_GROUP_PLAYERS : MAX_OTHER_PLAYERS;
    if (form.foursome.length < minGroup || form.foursome.length > maxGroup) {
      setSubmitState({
        loading: false,
        error: onBehalf
          ? "Select the 2-6 members who played."
          : "Select 1-5 other members who played with you.",
        success: "",
        canRetry: false,
        needsReauth: false,
      });
      return;
    }

    const members = onBehalf ? form.foursome : [legacyName, ...form.foursome];
    const missingOrInvalidScore = members.some(name => (
      form.scores[name] == null || String(form.scores[name]).trim() === "" ||
      !/^[+-]?\d+$/.test(String(form.scores[name]).trim()) ||
      Number(form.scores[name]) < -2147483648 || Number(form.scores[name]) > 2147483647
    ));
    if ((!onBehalf && !legacyName) || missingOrInvalidScore) {
      setSubmitState({
        loading: false,
        error: "Enter whole quarters won/lost for every player, including zero.",
        success: "",
        canRetry: false,
        needsReauth: false,
      });
      return;
    }

    try {
      const payload = {
        date: form.date,
        results: members.map(member => ({ member, score: Number(form.scores[member]) })),
        location: form.location.trim() || undefined,
        group: form.group.trim() || undefined,
        duration: form.duration.trim() || undefined,
      };
      let image = photoBase64;
      if (photoFile && !image) {
        image = await downscaleToBase64(photoFile, 1200);
        if (image) setPhotoBase64(image);
      }
      if (image) payload.image_base64 = image;
      const fingerprint = JSON.stringify(payload);
      if (!request.current || request.current.fingerprint !== fingerprint) {
        request.current = { fingerprint, key: crypto.randomUUID() };
      }
      const posted = await postMyRound(getToken, payload, request.current.key);
      setRoundLink(posted.game_id ? `/game/${posted.game_id}` : '/round-reconciliation');
      request.current = null;
      setSubmitState({
        loading: false,
        error: "",
        success: posted.status === 'held' ? 'Round identity needs review. No duplicate round was created.'
          : `Results posted for all ${posted.rounds?.length ?? members.length} players.`,
        canRetry: false,
        needsReauth: false,
      });
      setForm((current) => ({
        ...current,
        scores: {},
        location: "",
        group: "",
        duration: "",
        foursome: [],
      }));
      clearPhoto();
      if (onPosted) onPosted();
    } catch (error) {
      if (isRecoverableAuthError(error)) {
        // Silent refresh + fallback both failed — the session needs a real login.
        setSubmitState({
          loading: false,
          error: "Your sign-in expired. Try again, or sign in again to post your score.",
          success: "",
          canRetry: true,
          needsReauth: true,
        });
        return;
      }
      const message = error.message;
      setSubmitState({
        loading: false,
        error: message,
        success: "",
        canRetry: error.status !== 400 && error.status !== 409,
        needsReauth: false,
      });
      if (error.status === 400 && /link your roster/i.test(error.message)) {
        setShowLinkFlow(true);
      }
    }
  }, [form, legacyName, onBehalf, getToken, isRecoverableAuthError, onPosted, photoBase64, photoFile, clearPhoto]);

  const handleSubmit = (event) => {
    event.preventDefault();
    submitRound();
  };

  const handleLegacySelect = async (name) => {
    const result = await updateLegacyName(name);
    setShowLinkFlow(false);
    const pending = result?.status === "claim_pending";
    setSubmitState({
      loading: false,
      error: "",
      success: pending
        ? `${result.message} You can post your round once a club admin connects you.`
        : "Roster name linked. You can post your round now.",
      canRetry: false,
      needsReauth: false,
    });
  };

  return (
    <div className={`pr-form-root ${compact ? "compact" : ""}`}>
      {profileLoading && <p className="pr-muted">Loading profile...</p>}
      {profileError && <div className="pr-alert error">{profileError}</div>}
      {legacyName && !onBehalf && (
        <p className="pr-linked-name">
          Posting as <strong>{legacyName}</strong>
        </p>
      )}
      {!legacyName && !profileLoading && !onBehalf && (
        <div className="pr-alert warning">Link your roster name before posting a round.</div>
      )}

      <form onSubmit={handleSubmit} className="pr-form">
        <div className="pr-field-row">
          <label>
            Date
            <input
              type="date"
              value={form.date}
              onChange={(event) => updateForm("date", event.target.value)}
              required
            />
          </label>
        </div>

        {!compact && (
          <div className="pr-field-row">
            <label>
              Location <span>(optional)</span>
              <input
                type="text"
                value={form.location}
                onChange={(event) => updateForm("location", event.target.value)}
                placeholder="Wing Point"
              />
            </label>

            <label>
              Group <span>(optional)</span>
              <input
                type="text"
                value={form.group}
                onChange={(event) => updateForm("group", event.target.value)}
                placeholder="Morning game"
              />
            </label>

            <label>
              Duration <span>(optional)</span>
              <input
                type="text"
                value={form.duration}
                onChange={(event) => updateForm("duration", event.target.value)}
                placeholder="18 holes"
              />
            </label>
          </div>
        )}

        {isAdmin === true && (
          <label className="pr-admin-toggle">
            <input
              type="checkbox"
              checked={onBehalf}
              onChange={(event) => toggleOnBehalf(event.target.checked)}
            />
            Post on behalf of a group I didn't play in
          </label>
        )}

        <div>
          <label className="pr-standalone-label">Group members</label>
          {rosterLoading ? (
            <p className="pr-muted">Loading roster...</p>
          ) : rosterError ? (
            <div className="pr-alert error">{rosterError}</div>
          ) : (
            <GroupPicker
              players={players}
              currentName={legacyName}
              selectedNames={form.foursome}
              onChange={(foursome) => updateForm("foursome", foursome)}
              wholeGroup={onBehalf}
            />
          )}
        </div>

        <fieldset className="pr-field-row" disabled={submitState.loading}>
          <legend>Everyone's quarters won/lost</legend>
          {(onBehalf ? form.foursome : [legacyName, ...form.foursome]).filter(Boolean).map(name => (
            <label key={name}>
              {name} — quarters won/lost
              <input type="text" inputMode="text"
                value={form.scores[name] ?? ""} required placeholder="Example: -3, 0, or 8"
                onChange={event => setForm(current => ({ ...current, scores: { ...current.scores, [name]: normalizeMinus(event.target.value) } }))}
              />
            </label>
          ))}
        </fieldset>
        <p className="pr-muted">One person posts for the group. Results count immediately on the honor system.</p>

        <div className="pr-photo">
          <p className="pr-muted">Snap the scorecard (optional) — helps us double-check totals.</p>
          <input
            ref={photoInputRef}
            id="post-round-scorecard-photo"
            type="file"
            accept="image/*"
            capture="environment"
            className="pr-photo-input"
            aria-label="Add a photo of the scorecard"
            onChange={handlePhotoChange}
            disabled={submitState.loading}
          />
          {!photoPreview ? (
            <label htmlFor="post-round-scorecard-photo" className="pr-photo-button">
              Add a photo of the scorecard
            </label>
          ) : (
            <div className="pr-photo-preview">
              <img src={photoPreview} alt="Scorecard preview" />
              <div className="pr-photo-actions">
                <label htmlFor="post-round-scorecard-photo" className="pr-photo-replace">
                  Replace photo
                </label>
                <button type="button" className="secondary" onClick={clearPhoto}>
                  Remove photo
                </button>
              </div>
              {scanStatus === "checking" && (
                <p className="pr-muted">Checking photo against totals…</p>
              )}
              {scanStatus === "failed" && (
                <p className="pr-muted">Couldn’t check the photo — you can still post.</p>
              )}
            </div>
          )}
        </div>

        {scanWarning && !scanWarningDismissed && (
          <div className="pr-alert warning" role="status">
            <p>Your typed totals look different from the photo (you can still post):</p>
            <ul className="pr-scan-lines">
              {scanWarning.lines.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
            <div className="pr-alert-actions">
              <button type="button" className="secondary" onClick={() => setScanWarningDismissed(true)}>
                Dismiss
              </button>
            </div>
          </div>
        )}

        {submitState.error && (
          <div className="pr-alert error">
            <p>{submitState.error}</p>
            {(submitState.canRetry || submitState.needsReauth) && (
              <div className="pr-alert-actions">
                {submitState.canRetry && (
                  <button type="button" onClick={submitRound} disabled={submitState.loading}>
                    Try again
                  </button>
                )}
                {submitState.needsReauth && (
                  <button type="button" className="secondary" onClick={reauthenticate}>
                    Sign in again
                  </button>
                )}
              </div>
            )}
          </div>
        )}
        {submitState.success && <div className="pr-alert success">{submitState.success}
          {roundLink && <><Link to={roundLink}>Open round / review</Link>
            <button type="button" onClick={() => navigator.clipboard.writeText(`${window.location.origin}${roundLink}`)}>Copy link</button></>}
        </div>}

        <button type="submit" className="pr-submit" disabled={submitState.loading || rosterLoading || (!legacyName && !onBehalf)}>
          {submitState.loading ? "Posting..." : "Post foursome results"}
        </button>
      </form>

      {(showLinkFlow || (!legacyName && !profileLoading && !onBehalf)) && (
        <div className="pr-link-flow">
          <LegacyNameSelector
            currentName={legacyName}
            onSelect={handleLegacySelect}
            onSkip={() => setShowLinkFlow(false)}
          />
        </div>
      )}

      <style>{`
        .pr-form-root {
          color: #1f2937;
          overflow-wrap: anywhere;
        }

        .pr-form {
          display: grid;
          gap: 16px;
          margin-top: 12px;
        }

        .pr-field-row {
          display: grid;
          min-width: 0;
          grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
          gap: 16px;
        }

        .pr-form label,
        .pr-standalone-label {
          display: grid;
          min-width: 0;
          gap: 6px;
          font-weight: 700;
          color: #374151;
        }

        .pr-form label span {
          font-weight: 500;
          color: #6b7280;
        }

        .pr-form input {
          box-sizing: border-box;
          width: 100%;
          min-width: 0;
          border: 1px solid #d1d5db;
          border-radius: 10px;
          padding: 11px 12px;
          font-size: 16px;
        }

        .pr-form input:focus {
          outline: 2px solid #9acd7e;
          border-color: #2d5a27;
        }

        .pr-submit,
        .pr-alert button {
          background: #2d5a27;
          color: #ffffff;
          border: none;
          border-radius: 10px;
          padding: 11px 16px;
          font-weight: 700;
          cursor: pointer;
        }

        .pr-alert button.secondary {
          background: #ffffff;
          color: #2d5a27;
          border: 1px solid #2d5a27;
        }

        .pr-submit:disabled,
        .pr-player-grid button:disabled,
        .pr-alert button:disabled {
          opacity: 0.55;
          cursor: not-allowed;
        }

        .pr-linked-name {
          color: #4b5563;
        }

        .pr-form label.pr-admin-toggle {
          display: flex;
          align-items: center;
          gap: 10px;
        }

        .pr-form label.pr-admin-toggle input {
          width: auto;
        }

        .pr-muted {
          color: #6b7280;
        }

        .pr-alert {
          border-radius: 10px;
          padding: 12px 14px;
          margin: 4px 0;
        }

        .pr-alert p {
          margin: 0;
        }

        .pr-alert-actions {
          display: flex;
          gap: 10px;
          margin-top: 10px;
          flex-wrap: wrap;
        }

        .pr-alert.error {
          background: #fee2e2;
          color: #991b1b;
          border: 1px solid #fecaca;
        }

        .pr-alert.warning {
          background: #fef3c7;
          color: #92400e;
          border: 1px solid #fde68a;
        }

        .pr-alert.success {
          background: #dcfce7;
          color: #166534;
          border: 1px solid #bbf7d0;
        }

        .pr-selected-foursome {
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
          min-height: 42px;
          align-items: center;
          margin: 8px 0 12px;
        }

        .pr-selected-foursome button,
        .pr-player-grid button {
          border: 1px solid #d1d5db;
          border-radius: 999px;
          background: #f9fafb;
          color: #374151;
          padding: 8px 12px;
          cursor: pointer;
        }

        .pr-selected-foursome button,
        .pr-player-grid button.selected {
          background: #e7f5e4;
          border-color: #2d5a27;
          color: #1f3b1b;
          font-weight: 700;
        }

        .pr-player-grid {
          display: grid;
          grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
          gap: 8px;
          max-height: 260px;
          overflow: auto;
          padding: 2px;
        }

        .pr-form-root.compact .pr-player-grid {
          max-height: 180px;
        }

        .pr-link-flow {
          margin-top: 20px;
          border-top: 1px solid #e5e7eb;
          padding-top: 20px;
        }

        .pr-photo {
          position: relative;
          display: grid;
          gap: 10px;
        }

        /* Beat .pr-form input { width: 100% } so the hidden file input cannot
           widen the page on narrow phones (iOS layout e2e). */
        .pr-form input.pr-photo-input {
          position: absolute;
          width: 1px;
          height: 1px;
          padding: 0;
          margin: -1px;
          border: 0;
          opacity: 0;
          overflow: hidden;
          clip: rect(0, 0, 0, 0);
        }

        .pr-photo-button,
        .pr-photo-replace {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          border: 1px dashed #2d5a27;
          border-radius: 10px;
          padding: 12px 14px;
          color: #2d5a27;
          background: #f3faf1;
          font-weight: 700;
          cursor: pointer;
        }

        .pr-photo-preview {
          display: grid;
          gap: 10px;
        }

        .pr-photo-preview img {
          width: 100%;
          max-height: 220px;
          object-fit: contain;
          border-radius: 10px;
          border: 1px solid #d1d5db;
          background: #f9fafb;
        }

        .pr-photo-actions {
          display: flex;
          flex-wrap: wrap;
          gap: 10px;
          align-items: center;
        }

        .pr-scan-lines {
          margin: 8px 0 0;
          padding-left: 18px;
        }
      `}</style>
    </div>
  );
};

export default PostRoundForm;
