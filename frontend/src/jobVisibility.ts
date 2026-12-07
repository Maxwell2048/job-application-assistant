import type { Job } from './api'

export function isArchivedJob(job: Job): boolean {
  return ['screened_out', 'expired', 'blocked'].includes(job.status)
    || (job.screening?.decision === 'skip' && !['queued', 'processing'].includes(job.status))
}

/** Levels the board folds away below the junior board; the user applies mainly for junior roles. */
export const COLLAPSED_LEVELS = ['mid', 'senior'] as const

/** The level the fit screen assigned, if it ran. */
export function fitLevel(job: Job): string | undefined {
  return job.screening?.rule_result.fit?.level
}

/** Mid and senior jobs live in the folded sections; junior, graduate and unclear ones stay on the board. */
export function isCollapsedLevel(job: Job): boolean {
  return (COLLAPSED_LEVELS as readonly string[]).includes(fitLevel(job) ?? '')
}

/** Kinds of work the candidate aims for; the backend's role_family_actions set these to "run". */
export const TARGET_FAMILIES = ['software_dev', 'data_ai'] as const

/** Software and data/AI jobs, and jobs the fit screen has not classified, are on target. */
export function isOnTarget(job: Job): boolean {
  const family = job.screening?.rule_result.fit?.role_family
  return !family || (TARGET_FAMILIES as readonly string[]).includes(family)
}

/** The folded group a job belongs to: 'mid' or 'senior' by level, 'other' for a junior or
 * unclear job outside the target families, or '' for the main board. Mirrors screen.collapsed_group. */
export type CollapsedGroup = '' | 'mid' | 'senior' | 'other'
export function collapsedGroup(job: Job): CollapsedGroup {
  const level = fitLevel(job)
  if (level === 'mid' || level === 'senior') return level
  return isOnTarget(job) ? '' : 'other'
}
