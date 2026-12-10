import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useAuth0 } from '@auth0/auth0-react';
import { useAccessToken } from '../hooks/useAccessToken';
import { apiConfig } from '../config/api.config';
import { useTheme } from '../theme/Provider';
import useTeeTimes from '../hooks/useTeeTimes';
import ClubPlayerSection from '../components/auth/ClubPlayerSection';
import PlayerAvailability from '../components/signup/PlayerAvailability';
import EmailPreferences from '../components/signup/EmailPreferences';
import MyMatches from '../components/signup/MyMatches';
import { FORETEES_ENABLED } from '../config/features';
import { playerDisplayName } from '../utils/playerDisplayName';
import { parseCalendarDate } from '../utils/dates';
import { formatAverageQuarters } from '../utils/formatAverageQuarters';
import { formatQuarters } from '../utils/quarters';
import ScorecardLink from '../components/game/leaderboard/ScorecardLink';

const STORAGE_KEY = 'wgp_account_settings';

export const recentGameTime = (value) => {
  if (/^\d{4}-\d{2}-\d{2}$/.test(value || '')) {
    const parsed = parseCalendarDate(value);
    if (parsed) return parsed.getTime();
  }
  return new Date(value).getTime();
};

export const formatRoundDate = (value) => {
  // Calendar dates have no timezone; timestamps still display in local time.
  const parsed = /^\d{4}-\d{2}-\d{2}$/.test(value || '') ? parseCalendarDate(value) : null;
  return (parsed || new Date(value)).toLocaleDateString();
};

const loadSettings = () => {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored) return JSON.parse(stored);
  } catch {
    // ignore
  }
  return null;
};

const saveSettings = (settings) => {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // ignore
  }
};

/**
 * Gather personal stats from localStorage game history
 */
const gatherStats = () => {
  const stats = {
    gamesPlayed: 0,
    totalEarnings: 0,
    averageScore: 0,
    bestScore: null,
    recentGames: [],
  };

  try {
    // Scan localStorage for completed game data
    const keys = Object.keys(localStorage);
    const gameKeys = keys.filter(k => k.startsWith('wgp_game_result_') || k.startsWith('wgp_completed_'));
    const sessionKeys = keys.filter(k => k.startsWith('wgp_session_'));

    let totalScores = 0;
    let scoreCount = 0;

    // Check completed game results
    gameKeys.forEach(key => {
      try {
        const data = JSON.parse(localStorage.getItem(key));
        if (data) {
          stats.gamesPlayed++;
          if (typeof data.earnings === 'number') stats.totalEarnings += data.earnings;
          if (typeof data.totalScore === 'number') {
            totalScores += data.totalScore;
            scoreCount++;
            if (stats.bestScore === null || data.totalScore < stats.bestScore) {
              stats.bestScore = data.totalScore;
            }
          }
          if (data.date || data.completedAt) {
            stats.recentGames.push({
              date: data.date || data.completedAt,
              score: data.totalScore,
              earnings: data.earnings,
              course: data.courseName || data.course,
            });
          }
        }
      } catch {
        // skip malformed entries
      }
    });

    // Also check session data for completed sessions
    sessionKeys.forEach(key => {
      try {
        const data = JSON.parse(localStorage.getItem(key));
        if (data && data.status === 'completed') {
          // Avoid double-counting if already counted above
          const gameId = key.replace('wgp_session_', '');
          const alreadyCounted = gameKeys.some(gk => gk.includes(gameId));
          if (!alreadyCounted) {
            stats.gamesPlayed++;
          }
        }
      } catch {
        // skip
      }
    });

    if (scoreCount > 0) {
      stats.averageScore = Math.round(totalScores / scoreCount);
    }

    // Sort recent games by date, newest first
    stats.recentGames.sort((a, b) => recentGameTime(b.date) - recentGameTime(a.date));
    stats.recentGames = stats.recentGames.slice(0, 5);
  } catch {
    // If anything fails, return defaults
  }

  return stats;
};

/**
 * Club history lives on the server (sheet + attested + in-app rounds).
 * localStorage only ever holds rounds played in this one browser, so it looks
 * empty on a new device or after the app moves to a different domain.
 *
 * ``score`` / quarters on these rounds is won/lost wager units, not strokes.
 */
export const mapClubHistoryToStats = (history) => {
  if (!history?.found) return null;

  // Unknown totals stay unavailable; a canonical NULL is not the number zero.
  return {
    gamesPlayed: history.scored_round_count ?? history.rounds_played ?? 0,
    knownParticipation: history.known_participation_count ?? null,
    incompleteRounds: history.incomplete_round_count ?? null,
    totalEarnings: history.total_quarters ?? null,
    averageScore: history.average_per_round ?? null,
    bestScore: history.best_round ?? null,
    recentGames: (history.recent_rounds || []).map((round, index) => ({
      key: round.game_id ? `${round.game_id}-${round.participant_id ?? index}` : `round-${index}`,
      date: round.date || round.date_display,
      game_id: round.game_id ?? null,
      score: round.score ?? null,
      earnings: round.score ?? null,
      scoreEligible: round.score_eligible !== false,
      course: round.location || 'Round',
    })),
  };
};

export const fetchClubHistory = async (token) => {
  try {
    const resp = await fetch(`${apiConfig.baseUrl}/players/me/history?recent_limit=5`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!resp.ok) return null;
    return mapClubHistoryToStats(await resp.json());
  } catch {
    // Missing history must not surface as a profile-load failure.
    return null;
  }
};

function AccountPage() {
  const { user, isAuthenticated, logout } = useAuth0();
  const { getToken } = useAccessToken();
  const theme = useTheme();
  const [editing, setEditing] = useState(false);
  const [saved, setSaved] = useState(false);
  const [stats, setStats] = useState(null);
  const [settings, setSettings] = useState({
    displayName: '',
    handicap: '',
    homeCourse: 'Wing Point Golf & Country Club',
    preferredTees: 'white',
    bettingStyle: 'moderate',
    venmoHandle: '',
    description: '',
  });
  const [descriptionSyncError, setDescriptionSyncError] = useState(null); // 'load' | 'save' | null
  const [venmoStatus, setVenmoStatus] = useState(null); // 'saving' | 'saved' | 'error' | null
  // Last handle the server has, so an unchanged box doesn't re-save.
  const venmoSavedRef = useRef(null);

  const putVenmo = useCallback(async (token, handle) => {
    setVenmoStatus('saving');
    try {
      const resp = await fetch(`${apiConfig.baseUrl}/players/me/venmo`, {
        method: 'PUT',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ venmo_handle: handle }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const saved = (await resp.json())?.venmo_handle || '';
      venmoSavedRef.current = saved;
      setSettings(prev => ({ ...prev, venmoHandle: saved }));
      setVenmoStatus('saved');
    } catch {
      setVenmoStatus('error');
    }
  }, []);

  // Saves the Venmo handle to the server as soon as the box loses focus, so it
  // can't be lost by clicking a different card's Save button.
  const saveVenmo = useCallback(async () => {
    const handle = (settings.venmoHandle || '').trim();
    if (venmoSavedRef.current === null || handle === venmoSavedRef.current) return;
    try {
      await putVenmo(await getToken(), handle);
    } catch {
      setVenmoStatus('error');
    }
  }, [settings.venmoHandle, getToken, putVenmo]);

  // Load settings from localStorage, then merge description from backend
  useEffect(() => {
    const stored = loadSettings();
    if (stored) {
      setSettings(prev => ({ ...prev, ...stored }));
    } else if (user?.name) {
      setSettings(prev => ({ ...prev, displayName: playerDisplayName(null, user) }));
    }
    setStats(gatherStats());

    if (isAuthenticated) {
      getToken()
        .then(async (token) => {
          const profileResp = await fetch(`${apiConfig.baseUrl}/players/me`, {
            headers: { Authorization: `Bearer ${token}` },
          });
          if (!profileResp.ok) throw new Error(`HTTP ${profileResp.status}`);
          const profile = await profileResp.json();

          setSettings(prev => ({ ...prev, displayName: playerDisplayName(profile, user) }));

          setDescriptionSyncError(null);
          if (profile?.description != null) {
            setSettings(prev => ({ ...prev, description: profile.description || '' }));
          }

          // The server owns the Venmo handle. A handle saved only in this browser
          // (before it was persisted server-side) is uploaded once, not dropped.
          const localVenmo = (stored?.venmoHandle || '').trim();
          if (profile?.venmo_handle) {
            venmoSavedRef.current = profile.venmo_handle;
            setSettings(prev => ({ ...prev, venmoHandle: profile.venmo_handle }));
          } else if (localVenmo) {
            venmoSavedRef.current = '';
            await putVenmo(token, localVenmo);
          } else {
            venmoSavedRef.current = '';
          }

          const clubStats = await fetchClubHistory(token);
          if (clubStats) {
            setStats(clubStats);
          }
        })
        .catch(() => {
          // If we can't load the saved bio, saving could silently wipe it —
          // surface a warning in the edit form instead of failing silently.
          setDescriptionSyncError('load');
        });
    }
  }, [user, isAuthenticated, getToken, putVenmo]);

  const handleSave = useCallback(async () => {
    saveSettings(settings);
    await saveVenmo();
    // Persist description to backend
    try {
      const token = await getToken();
      const resp = await fetch(`${apiConfig.baseUrl}/players/me/description`, {
        method: 'PUT',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ description: settings.description || '' }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      setDescriptionSyncError(null);
    } catch {
      // Other settings saved to localStorage; bio didn't reach the backend
      setDescriptionSyncError('save');
    }
    setEditing(false);
    setSaved(true);
    setTimeout(() => setSaved(false), 2000);
  }, [settings, getToken, saveVenmo]);

  const handleChange = (field, value) => {
    setSettings(prev => ({ ...prev, [field]: value }));
  };

  const handleLogout = () => {
    logout({ logoutParams: { returnTo: window.location.origin } });
  };

  // Styles
  const containerStyle = {
    maxWidth: '700px',
    margin: '0 auto',
    padding: '24px 16px 100px',
  };

  const cardStyle = {
    ...theme.cardStyle,
    marginBottom: '20px',
    padding: '24px',
  };

  const sectionTitle = {
    fontSize: '18px',
    fontWeight: 700,
    color: theme.colors.textPrimary,
    marginBottom: '16px',
    margin: 0,
  };

  const labelStyle = {
    display: 'block',
    fontSize: '13px',
    fontWeight: 600,
    color: theme.colors.textSecondary,
    marginBottom: '6px',
    textTransform: 'uppercase',
    letterSpacing: '0.5px',
  };

  const inputStyle = {
    ...theme.inputStyle,
    boxSizing: 'border-box',
    marginBottom: '16px',
  };

  const selectStyle = {
    ...inputStyle,
    appearance: 'auto',
  };

  const statBoxStyle = {
    textAlign: 'center',
    padding: '16px 8px',
    background: theme.isDark ? theme.colors.gray200 : theme.colors.gray50,
    borderRadius: '12px',
    flex: '1 1 0',
    minWidth: '0',
  };

  const statValueStyle = {
    fontSize: '24px',
    fontWeight: 700,
    color: theme.colors.primary,
    lineHeight: 1.2,
  };

  const statLabelStyle = {
    fontSize: '12px',
    color: theme.colors.textSecondary,
    marginTop: '4px',
    fontWeight: 500,
  };

  return (
    <div style={containerStyle}>
      {/* Profile Header */}
      <div style={{
        ...cardStyle,
        display: 'flex',
        alignItems: 'center',
        gap: '20px',
        padding: '28px 24px',
      }}>
        {/* Avatar */}
        <div style={{
          width: '72px',
          height: '72px',
          borderRadius: '50%',
          overflow: 'hidden',
          flexShrink: 0,
          border: `3px solid ${theme.colors.primary}`,
          background: theme.colors.gray200,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
        }}>
          {user?.picture ? (
            <img
              src={user.picture}
              alt={user.name || 'Profile'}
              style={{ width: '100%', height: '100%', objectFit: 'cover' }}
            />
          ) : (
            <span style={{ fontSize: '32px', color: theme.colors.primary, fontWeight: 700 }}>
              {(settings.displayName || user?.name || 'U').charAt(0).toUpperCase()}
            </span>
          )}
        </div>

        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{
            fontSize: '22px',
            fontWeight: 700,
            color: theme.colors.textPrimary,
            marginBottom: '4px',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}>
            {settings.displayName || user?.name || 'Player'}
          </div>
          <div style={{
            fontSize: '14px',
            color: theme.colors.textSecondary,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}>
            {user?.email || ''}
          </div>
          {settings.handicap && (
            <div style={{
              display: 'inline-block',
              marginTop: '8px',
              padding: '4px 12px',
              background: theme.isDark ? 'rgba(16, 185, 129, 0.15)' : 'rgba(4, 120, 87, 0.1)',
              color: theme.colors.primary,
              borderRadius: '20px',
              fontSize: '13px',
              fontWeight: 600,
            }}>
              Handicap: {settings.handicap}
            </div>
          )}
        </div>
      </div>

      {/* Club player link — required for signups and available after onboarding skip. */}
      {isAuthenticated && (
        <ClubPlayerSection
          cardStyle={cardStyle}
          sectionTitle={sectionTitle}
          theme={theme}
        />
      )}

      {/* Personal Stats */}
      <div style={cardStyle}>
        <h3 style={sectionTitle}>Personal Stats</h3>

        {stats && (stats.gamesPlayed > 0 || stats.knownParticipation > 0 || stats.recentGames.length > 0) ? (
          <>
            <div style={{
              display: 'flex',
              gap: '12px',
              marginTop: '16px',
              flexWrap: 'wrap',
            }}>
              <div style={statBoxStyle}>
                <div style={statValueStyle}>{stats.gamesPlayed}</div>
                <div style={statLabelStyle}>Scored Rounds</div>
              </div>
              {stats.knownParticipation != null && (
                <div style={statBoxStyle}>
                  <div style={statValueStyle}>{stats.knownParticipation}</div>
                  <div style={statLabelStyle}>Known Appearances</div>
                </div>
              )}
              {stats.incompleteRounds > 0 && (
                <div style={statBoxStyle}>
                  <div style={statValueStyle}>{stats.incompleteRounds}</div>
                  <div style={statLabelStyle}>Incomplete / Provisional</div>
                </div>
              )}
              <div style={statBoxStyle}>
                <div style={{
                  ...statValueStyle,
                  color: stats.totalEarnings == null ? theme.colors.textSecondary
                    : stats.totalEarnings >= 0 ? theme.colors.success : theme.colors.error,
                }}>
                  {stats.totalEarnings == null ? 'Unavailable' : formatQuarters(stats.totalEarnings)}
                </div>
                <div style={statLabelStyle}>Quarters</div>
              </div>
            </div>

            <div style={{
              display: 'flex',
              gap: '12px',
              marginTop: '12px',
              flexWrap: 'wrap',
            }}>
              <div style={statBoxStyle}>
                <div style={{
                  ...statValueStyle,
                  color: stats.averageScore == null ? theme.colors.textSecondary
                    : stats.averageScore >= 0 ? theme.colors.success : theme.colors.error,
                }}>
                  {formatAverageQuarters(stats.averageScore) ?? 'Unavailable'}
                </div>
                <div style={statLabelStyle}>Avg Quarters (scored rounds)</div>
              </div>
              <div style={statBoxStyle}>
                <div style={{
                  ...statValueStyle,
                  color: stats.bestScore == null ? theme.colors.textSecondary
                    : stats.bestScore >= 0 ? theme.colors.success : theme.colors.error,
                }}>
                  {stats.bestScore == null ? 'Unavailable' : formatQuarters(stats.bestScore)}
                </div>
                <div style={statLabelStyle}>Best Round</div>
              </div>
            </div>

            {/* Recent Games */}
            {stats.recentGames.length > 0 && (
              <div style={{ marginTop: '20px' }}>
                <div style={{
                  fontSize: '14px',
                  fontWeight: 600,
                  color: theme.colors.textSecondary,
                  marginBottom: '10px',
                }}>
                  Recent Rounds
                </div>
                {stats.recentGames.map((game, i) => (
                  <div key={game.key || i} style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    padding: '10px 12px',
                    background: i % 2 === 0
                      ? (theme.isDark ? theme.colors.gray100 : theme.colors.gray50)
                      : 'transparent',
                    borderRadius: '8px',
                  }}>
                    <div>
                      <div style={{ fontSize: '14px', color: theme.colors.textPrimary, fontWeight: 500 }}>
                        {game.course || 'Round'}
                      </div>
                      <div style={{ fontSize: '12px', color: theme.colors.textSecondary }}>
                        {formatRoundDate(game.date)}
                      </div>
                      <ScorecardLink gameId={game.game_id} className="text-sm text-blue-700 hover:underline" />
                    </div>
                    <div style={{ textAlign: 'right' }}>
                      {game.earnings == null && <span>Not recorded</span>}
                      {game.scoreEligible === false && <span>Incomplete — excluded from score standings</span>}
                      {game.earnings != null && (
                        <div style={{
                          fontSize: '14px',
                          fontWeight: 600,
                          color: game.earnings >= 0 ? theme.colors.success : theme.colors.error,
                        }}>
                          {formatQuarters(game.earnings)}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </>
        ) : (
          <div style={{
            textAlign: 'center',
            padding: '32px 16px',
            color: theme.colors.textSecondary,
          }}>
            <div style={{ fontSize: '40px', marginBottom: '12px' }}>
              {isAuthenticated ? '🏌️' : '🔒'}
            </div>
            <p style={{ margin: 0, fontSize: '15px' }}>
              {isAuthenticated
                ? 'No game data yet. Play some rounds to see your stats here!'
                : 'Log in to track your personal stats.'}
            </p>
          </div>
        )}
      </div>

      {/* Account Settings */}
      <div style={cardStyle}>
        <div style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          marginBottom: '16px',
        }}>
          <h3 style={{ ...sectionTitle, marginBottom: 0 }}>Account Settings</h3>
          {!editing ? (
            <button
              onClick={() => setEditing(true)}
              style={{
                ...theme.buttonStyle,
                padding: '8px 16px',
                fontSize: '14px',
                background: 'transparent',
                color: theme.colors.primary,
                border: `1px solid ${theme.colors.primary}`,
              }}
            >
              Edit
            </button>
          ) : (
            <div style={{ display: 'flex', gap: '8px' }}>
              <button
                onClick={() => setEditing(false)}
                style={{
                  ...theme.buttonStyle,
                  padding: '8px 16px',
                  fontSize: '14px',
                  background: theme.colors.gray200,
                  color: theme.colors.textPrimary,
                }}
              >
                Cancel
              </button>
              <button
                onClick={handleSave}
                style={{
                  ...theme.buttonStyle,
                  padding: '8px 16px',
                  fontSize: '14px',
                }}
              >
                Save
              </button>
            </div>
          )}
        </div>

        {saved && (
          <div style={{
            padding: '10px 16px',
            background: theme.isDark ? 'rgba(16, 185, 129, 0.15)' : '#ecfdf5',
            color: theme.colors.success,
            borderRadius: '8px',
            fontSize: '14px',
            fontWeight: 500,
            marginBottom: '16px',
          }}>
            {descriptionSyncError === 'save'
              ? 'Settings saved — but your bio couldn\'t sync to the server. Try saving again.'
              : 'Settings saved successfully'}
          </div>
        )}

        {editing ? (
          <div>
            <label style={labelStyle}>Display Name</label>
            <input
              type="text"
              value={settings.displayName}
              onChange={(e) => handleChange('displayName', e.target.value)}
              placeholder="Your display name"
              style={inputStyle}
            />

            <label style={labelStyle}>Handicap</label>
            <input
              type="number"
              min="0"
              max="54"
              step="0.1"
              value={settings.handicap}
              onChange={(e) => handleChange('handicap', e.target.value)}
              placeholder="e.g., 12.5"
              style={inputStyle}
            />

            <label style={labelStyle}>Home Course</label>
            <input
              type="text"
              value={settings.homeCourse}
              onChange={(e) => handleChange('homeCourse', e.target.value)}
              placeholder="Your home course"
              style={inputStyle}
            />

            <label style={labelStyle}>Preferred Tees</label>
            <select
              value={settings.preferredTees}
              onChange={(e) => handleChange('preferredTees', e.target.value)}
              style={selectStyle}
            >
              <option value="red">Red</option>
              <option value="white">White</option>
              <option value="blue">Blue</option>
              <option value="black">Black</option>
              <option value="gold">Gold</option>
            </select>

            <label style={labelStyle}>Betting Style</label>
            <select
              value={settings.bettingStyle}
              onChange={(e) => handleChange('bettingStyle', e.target.value)}
              style={selectStyle}
            >
              <option value="conservative">Conservative</option>
              <option value="moderate">Moderate</option>
              <option value="aggressive">Aggressive</option>
            </select>

            <label style={labelStyle}>Venmo Handle</label>
            <input
              type="text"
              value={settings.venmoHandle}
              onChange={(e) => handleChange('venmoHandle', e.target.value)}
              onBlur={saveVenmo}
              placeholder="@your-venmo"
              style={inputStyle}
            />
            {venmoStatus && (
              <p
                role={venmoStatus === 'error' ? 'alert' : 'status'}
                style={{ margin: '-8px 0 12px', fontSize: '12px', color: venmoStatus === 'error' ? '#b91c1c' : '#6b7280' }}
              >
                {{ saving: 'Saving…', saved: 'Venmo handle saved', error: 'Couldn’t save your Venmo handle. Click in the box and out again to retry.' }[venmoStatus]}
              </p>
            )}

            <label style={labelStyle}>About Me</label>
            <textarea
              value={settings.description}
              onChange={(e) => handleChange('description', e.target.value)}
              placeholder="A sentence or two about your game, style, or anything else..."
              rows={3}
              maxLength={300}
              style={{ ...inputStyle, resize: 'vertical', fontFamily: 'inherit' }}
            />
            <div style={{ fontSize: 11, color: '#9ca3af', marginTop: -8, marginBottom: 8, textAlign: 'right' }}>
              {(settings.description || '').length}/300
            </div>
            {descriptionSyncError === 'load' && (
              <div style={{ fontSize: 12, color: '#b45309', background: '#fffbeb', border: '1px solid #fde68a', borderRadius: 8, padding: '6px 10px', marginBottom: 8 }}>
                ⚠️ Couldn't load your saved bio — saving now may overwrite it.
              </div>
            )}
          </div>
        ) : (
          <div>
            <SettingRow
              label="Display Name"
              value={settings.displayName || user?.name || 'Not set'}
              theme={theme}
            />
            <SettingRow
              label="Handicap"
              value={settings.handicap || 'Not set'}
              theme={theme}
            />
            <SettingRow
              label="Home Course"
              value={settings.homeCourse || 'Not set'}
              theme={theme}
            />
            <SettingRow
              label="Preferred Tees"
              value={settings.preferredTees
                ? settings.preferredTees.charAt(0).toUpperCase() + settings.preferredTees.slice(1)
                : 'Not set'}
              theme={theme}
            />
            <SettingRow
              label="Betting Style"
              value={settings.bettingStyle
                ? settings.bettingStyle.charAt(0).toUpperCase() + settings.bettingStyle.slice(1)
                : 'Not set'}
              theme={theme}
            />
            <SettingRow
              label="Venmo"
              value={settings.venmoHandle || 'Not set'}
              theme={theme}
            />
            <SettingRow
              label="About Me"
              value={settings.description || 'Not set'}
              theme={theme}
              noBorder
            />
          </div>
        )}
      </div>

      {/* My Availability */}
      {isAuthenticated && (
        <div style={cardStyle}>
          <h3 style={{ ...sectionTitle, marginBottom: '4px' }}>My Availability</h3>
          <p style={{ fontSize: '14px', color: theme.colors.textSecondary, margin: '0 0 16px 0' }}>
            Set your preferred times each week — used by Find a Game to suggest matches.
          </p>
          <PlayerAvailability />
        </div>
      )}

      {/* My Matches */}
      {isAuthenticated && (
        <div style={cardStyle}>
          <h3 style={{ ...sectionTitle, marginBottom: '4px' }}>My Matches</h3>
          <p style={{ fontSize: '14px', color: theme.colors.textSecondary, margin: '0 0 16px 0' }}>
            {FORETEES_ENABLED
              ? 'Accept or decline match suggestions. Once everyone confirms, book a tee time together.'
              : 'Accept or decline match suggestions. Once everyone confirms, arrange a tee time directly with the club.'}
          </p>
          <MyMatches />
        </div>
      )}

      {/* Email Preferences */}
      {isAuthenticated && (
        <div style={cardStyle}>
          <h3 style={{ ...sectionTitle, marginBottom: '4px' }}>Email Notifications</h3>
          <p style={{ fontSize: '14px', color: theme.colors.textSecondary, margin: '0 0 16px 0' }}>
            Control what emails you receive from WGP.
          </p>
          <EmailPreferences />
        </div>
      )}

      {/* ForeTees Integration */}
      {FORETEES_ENABLED && isAuthenticated && (
        <ForeteesSection cardStyle={cardStyle} sectionTitle={sectionTitle} inputStyle={inputStyle} labelStyle={labelStyle} theme={theme} />
      )}

      {/* Auth Info */}
      {isAuthenticated && (
        <div style={cardStyle}>
          <h3 style={sectionTitle}>Account</h3>
          <SettingRow
            label="Email"
            value={user?.email || 'N/A'}
            theme={theme}
          />
          <SettingRow
            label="Auth Provider"
            value="Auth0"
            theme={theme}
            noBorder
          />
        </div>
      )}

      {/* Logout Button */}
      {isAuthenticated && (
        <button
          onClick={handleLogout}
          style={{
            width: '100%',
            padding: '16px',
            background: 'transparent',
            color: theme.colors.error,
            border: `2px solid ${theme.colors.error}`,
            borderRadius: '12px',
            fontSize: '16px',
            fontWeight: 600,
            cursor: 'pointer',
            transition: 'all 0.2s',
            marginBottom: '20px',
          }}
        >
          Log Out
        </button>
      )}
    </div>
  );
}

function ForeteesSection({ cardStyle, sectionTitle, inputStyle, labelStyle, theme }) {
  const {
    credentialsStatus,
    fetchCredentialsStatus,
    saveCredentials,
    removeCredentials,
  } = useTeeTimes();

  const [ftUsername, setFtUsername] = useState('');
  const [ftPassword, setFtPassword] = useState('');
  const [ftSaving, setFtSaving] = useState(false);
  const [ftMessage, setFtMessage] = useState(null);

  useEffect(() => {
    fetchCredentialsStatus();
  }, [fetchCredentialsStatus]);

  const handleSaveCredentials = async () => {
    if (!ftUsername.trim() || !ftPassword.trim()) {
      setFtMessage({ type: 'error', text: 'Username and password are required.' });
      return;
    }
    setFtSaving(true);
    setFtMessage(null);
    try {
      await saveCredentials(ftUsername.trim(), ftPassword);
      setFtPassword('');
      setFtMessage({ type: 'success', text: 'Credentials saved and verified.' });
    } catch (err) {
      setFtMessage({ type: 'error', text: err.message || 'Failed to save credentials.' });
    } finally {
      setFtSaving(false);
    }
  };

  const handleRemoveCredentials = async () => {
    setFtSaving(true);
    setFtMessage(null);
    try {
      await removeCredentials();
      setFtUsername('');
      setFtPassword('');
      setFtMessage({ type: 'success', text: 'Credentials removed.' });
    } catch (err) {
      setFtMessage({ type: 'error', text: err.message || 'Failed to remove credentials.' });
    } finally {
      setFtSaving(false);
    }
  };

  const isConfigured = credentialsStatus?.configured;

  return (
    <div style={cardStyle}>
      <h3 style={sectionTitle}>ForeTees Integration</h3>

      {/* Status */}
      <div style={{
        padding: '10px 16px',
        background: isConfigured
          ? (theme.isDark ? 'rgba(16, 185, 129, 0.15)' : '#ecfdf5')
          : (theme.isDark ? theme.colors.gray200 : '#f9fafb'),
        color: isConfigured ? theme.colors.success : theme.colors.textSecondary,
        borderRadius: '8px',
        fontSize: '14px',
        fontWeight: 500,
        marginBottom: '16px',
      }}>
        {isConfigured
          ? `Connected as ${credentialsStatus.username}`
          : 'Not configured — enter your ForeTees login to book under your own account.'}
      </div>

      {/* Feedback message */}
      {ftMessage && (
        <div style={{
          padding: '10px 16px',
          background: ftMessage.type === 'success'
            ? (theme.isDark ? 'rgba(16, 185, 129, 0.15)' : '#ecfdf5')
            : (theme.isDark ? 'rgba(239, 68, 68, 0.15)' : '#fef2f2'),
          color: ftMessage.type === 'success' ? theme.colors.success : theme.colors.error,
          borderRadius: '8px',
          fontSize: '14px',
          fontWeight: 500,
          marginBottom: '16px',
        }}>
          {ftMessage.text}
        </div>
      )}

      {/* Form */}
      <div>
        <label style={labelStyle}>ForeTees Username</label>
        <input
          type="text"
          value={ftUsername}
          onChange={(e) => setFtUsername(e.target.value)}
          placeholder={isConfigured ? credentialsStatus.username : 'e.g., 1453-smith'}
          style={inputStyle}
          disabled={ftSaving}
        />

        <label style={labelStyle}>ForeTees Password</label>
        <input
          type="password"
          value={ftPassword}
          onChange={(e) => setFtPassword(e.target.value)}
          placeholder={isConfigured ? '(unchanged)' : 'Your ForeTees password'}
          style={inputStyle}
          disabled={ftSaving}
        />

        <div style={{ display: 'flex', gap: '8px', marginTop: '4px' }}>
          <button
            onClick={handleSaveCredentials}
            disabled={ftSaving}
            style={{
              ...theme.buttonStyle,
              padding: '10px 20px',
              fontSize: '14px',
              opacity: ftSaving ? 0.6 : 1,
            }}
          >
            {ftSaving ? 'Saving...' : 'Save Credentials'}
          </button>

          {isConfigured && (
            <button
              onClick={handleRemoveCredentials}
              disabled={ftSaving}
              style={{
                ...theme.buttonStyle,
                padding: '10px 20px',
                fontSize: '14px',
                background: 'transparent',
                color: theme.colors.error,
                border: `1px solid ${theme.colors.error}`,
                opacity: ftSaving ? 0.6 : 1,
              }}
            >
              Remove
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

function SettingRow({ label, value, theme, noBorder = false }) {
  return (
    <div style={{
      display: 'flex',
      justifyContent: 'space-between',
      alignItems: 'center',
      padding: '14px 0',
      borderBottom: noBorder ? 'none' : `1px solid ${theme.colors.border}`,
    }}>
      <span style={{
        fontSize: '14px',
        color: theme.colors.textSecondary,
        fontWeight: 500,
      }}>
        {label}
      </span>
      <span style={{
        fontSize: '15px',
        color: theme.colors.textPrimary,
        fontWeight: 500,
        textAlign: 'right',
        maxWidth: '60%',
        overflow: 'hidden',
        textOverflow: 'ellipsis',
        whiteSpace: 'nowrap',
      }}>
        {value}
      </span>
    </div>
  );
}

export default AccountPage;
