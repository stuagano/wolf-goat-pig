/**
 * Hooks Index
 *
 * Central export point for all custom hooks.
 * Import from here instead of individual files:
 *
 * import { useScoreValidation, useBettingState, useUIState } from '../hooks';
 */

// Score-related hooks
export { default as useScoreValidation, SCORE_CONSTRAINTS } from './useScoreValidation';

// Player and auth hooks
export { default as useAuth } from './useAuth';
export { default as usePlayerProfile } from './usePlayerProfile';

// Utility hooks
export { default as useFetchAsync } from './useFetchAsync';
export { default as useTutorialProgress } from './useTutorialProgress';

// Sync hooks (offline-first data management)
export { default as useSyncStatus, useHoleSync } from './useSyncStatus';

// Game state management hooks (refactored from SimpleScorekeeper)
export { default as useBettingState } from './useBettingState';
export { default as useUIState } from './useUIState';
export { default as useShotAnalysis } from './useShotAnalysis';
