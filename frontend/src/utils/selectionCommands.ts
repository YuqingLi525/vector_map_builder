export interface SelectionCommandItem {
  kind: string
  id: number
}

const fieldOptions = {
  baseline: { left: 'Left Boundary', centerline: 'Centerline', right: 'Right Boundary' },
  turn_direction: { left: 'Left', straight: 'Straight', right: 'Right' },
}

export const selectionCommandFields = {
  distance: { label: 'Target Distance (m)', type: 'number', defaultValue: '' },
  width: { label: 'Target Width (m)', type: 'number', defaultValue: '' },
  interval: { label: 'Sample Interval (m)', type: 'number', defaultValue: 1 },
  baseline: { label: 'Fixed Baseline', type: 'select', defaultValue: 'centerline', options: fieldOptions.baseline },
  turn_direction: { label: 'Turn Direction', type: 'select', defaultValue: 'straight', options: fieldOptions.turn_direction },
} as const

type CommandField = keyof typeof selectionCommandFields
type Selection = readonly SelectionCommandItem[]

interface CommandDefinition {
  command: string
  label: string
  applies: (selection: Selection) => boolean
  fields?: readonly CommandField[]
  orderHint?: string
}

function all(kind: string, min: number, max = min) {
  return (selection: Selection) =>
    selection.length >= min && selection.length <= max && selection.every(item => item.kind === kind)
}

const commands = [
  { command: 'enable_lane_change', label: 'Enable Lane Change', applies: all('line', 1, Infinity) },
  { command: 'line_to_polygon', label: 'Line to Polygon', applies: all('line', 1) },
  { command: 'polygon_to_line', label: 'Polygon to Line', applies: all('polygon', 1) },
  {
    command: 'polygon_from_lines', label: 'Polygon from Lines', applies: all('line', 2, Infinity),
    orderHint: 'Connect lines in selection order',
  },
  { command: 'create_area', label: 'Create Area', applies: all('line', 1, Infinity) },
  {
    command: 'point_distance', label: 'Set Point Distance', applies: all('point', 2, Infinity),
    fields: ['distance'], orderHint: 'Keep first point fixed and move others',
  },
  { command: 'add_linestring', label: 'Connect Points', applies: all('point', 2), orderHint: 'Connect points in selection order' },
  {
    command: 'extend_linestring', label: 'Extend LineString',
    applies: selection => selection.length === 2 &&
      selection.some(item => item.kind === 'line') && selection.some(item => item.kind === 'point'),
  },
  {
    command: 'join_lanelets', label: 'Join Lanelets', applies: all('lanelet', 2),
    orderHint: 'Join end of first lanelet to start of second',
  },
  {
    command: 'add_joint_lanelet', label: 'Add Connecting Lanelet', applies: all('lanelet', 2),
    fields: ['turn_direction', 'interval'], orderHint: 'Connect from first lanelet into second',
  },
  {
    command: 'unify_lanelets', label: 'Merge Lanelets', applies: all('lanelet', 2),
    orderHint: 'Merge along driving direction, keeping first ID',
  },
  {
    command: 'split_lanelet', label: 'Split Lanelet',
    applies: selection => selection.length === 3 &&
      selection[0].kind === 'point' && selection[1].kind === 'point' && selection[2].kind === 'lanelet',
    orderHint: 'Select two split points first, then the lanelet',
  },
  { command: 'straighten_lanelet', label: 'Straighten Lanelet', applies: all('lanelet', 1) },
  { command: 'change_lanelet_width', label: 'Change Width', applies: all('lanelet', 1), fields: ['width', 'baseline'] },
  { command: 'create_centerline', label: 'Generate Centerline', applies: all('lanelet', 1, Infinity) },
] as const satisfies readonly CommandDefinition[]

export type SelectionCommandName = typeof commands[number]['command']

export interface SelectionCommandRequest {
  command: SelectionCommandName
  options: Record<string, string | number>
}

export type SelectionCommand = CommandDefinition & { command: SelectionCommandName }

export function getSelectionCommands(selection: Selection, available?: readonly string[]): SelectionCommand[] {
  return commands.filter(item => (!available || available.includes(item.command)) && item.applies(selection))
}

export function getSelectionCommandOptions(
  command: SelectionCommand,
  values: Partial<Record<CommandField, string | number>>,
): SelectionCommandRequest['options'] | null {
  const options: SelectionCommandRequest['options'] = {}
  for (const field of command.fields ?? []) {
    const specification = selectionCommandFields[field]
    const value = values[field]
    if (specification.type === 'number') {
      if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return null
    } else if (typeof value !== 'string' || !Object.prototype.hasOwnProperty.call(specification.options, value)) {
      return null
    }
    options[field] = value
  }
  return options
}
