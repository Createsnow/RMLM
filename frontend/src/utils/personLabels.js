/** 标识仅用当前可见数据。重名时优先使用已有且不重复的工号。 */
export function personOptions(rows) {
  const people = new Map()
  for (const row of rows) {
    if (row.id && row.name) people.set(row.id, row)
  }
  const names = new Map()
  const numbers = new Map()
  for (const { name, emp_no } of people.values()) {
    names.set(name, (names.get(name) || 0) + 1)
    if (emp_no) numbers.set(emp_no, (numbers.get(emp_no) || 0) + 1)
  }
  return [...people.values()].map(({ id, name, emp_no }) => {
    const suffix = emp_no && numbers.get(emp_no) === 1 ? emp_no : '#' + id
    return { id, name, label: names.get(name) > 1 ? name + ' · ' + suffix : name }
  })
}

export function personLabels(rows) {
  return new Map(personOptions(rows).map(person => [person.id, person.label]))
}

export function legacyHolders(options, name) {
  if (!name) return []
  return options.filter(person => person.name === name)
}
