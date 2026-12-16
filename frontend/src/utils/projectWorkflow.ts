import type { MapProject, ProjectStatus } from '../api'

export const PROJECT_STATUS_LABELS: Record<ProjectStatus, string> = {
  in_progress: 'In Progress',
  needs_changes: 'Needs Changes',
  completed: 'Completed',
}

export const PROJECT_VIEWS = [
  { id: 'all', label: 'All Projects' },
  { id: 'completed', label: 'Completed' },
  { id: 'active', label: 'Active' },
  { id: 'upload', label: 'New / Upload' },
] as const

type ProjectView = typeof PROJECT_VIEWS[number]['id']
const allStatuses: ProjectStatus[] = ['in_progress', 'needs_changes', 'completed']

export interface ProjectListState {
  view: ProjectView
  keyword: string
  status: ProjectStatus | ''
  order: 'newest' | 'oldest'
}

export function projectStatuses(view: ProjectView): ProjectStatus[] {
  if (view === 'completed') return ['completed']
  if (view === 'active') return ['in_progress', 'needs_changes']
  return allStatuses
}

export function readProjectListState(search = ''): ProjectListState {
  const params = new URLSearchParams(search)
  const view = PROJECT_VIEWS.find(item => item.id === params.get('view'))?.id ?? 'all'
  return {
    view,
    keyword: params.get('q')?.slice(0, 80) ?? '',
    status: projectStatuses(view).find(status => status === params.get('status')) ?? '',
    order: params.get('order') === 'oldest' ? 'oldest' : 'newest',
  }
}

export function projectListUrl(state: ProjectListState, projectId?: string): string {
  const params = new URLSearchParams()
  if (projectId) params.set('project', projectId)
  if (state.view !== 'all') params.set('view', state.view)
  if (state.keyword.trim()) params.set('q', state.keyword.trim())
  if (state.status) params.set('status', state.status)
  if (state.order === 'oldest') params.set('order', 'oldest')
  return '?' + params.toString()
}

const formatTime = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' })

export function projectTime(value: string | null) {
  return value ? formatTime.format(new Date(value)) : 'Unknown'
}

export function filterProjects(projects: MapProject[], state: ProjectListState): MapProject[] {
  const allowed = projectStatuses(state.view)
  const keyword = state.keyword.trim().toLocaleLowerCase()
  const matching = projects.filter(project => allowed.includes(project.status) &&
    (!state.status || state.status === project.status) && project.name.toLocaleLowerCase().includes(keyword))
  return matching.sort((a, b) => {
    const tie = a.id.localeCompare(b.id)
    if (!a.updated_at || !b.updated_at) return Number(!a.updated_at) - Number(!b.updated_at) || tie
    const time = a.updated_at < b.updated_at ? -1 : Number(a.updated_at !== b.updated_at)
    return (state.order === 'oldest' ? time : -time) || tie
  })
}
