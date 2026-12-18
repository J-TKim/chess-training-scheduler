import EventKit
import Foundation

struct Update: Decodable {
    let id: String?
    let name: String?
    let date: String?
    let newName: String?
    let body: String?
    let completed: Bool?
    let newDate: String?
    let delete: Bool?
    let list: String?
}

struct PlanLists: Decodable {
    let lists: [String: String]
    let protected_lists: Set<String>
}

let usage = "Usage: reminders lists | dates <list>... | add <list> <tsv-path> | show <list>... | update <list>... | create-list <name> --like <list> | rename-list <list> <new-name> (dates, show and update also take --plan <plan.json> instead of lists)"

func writeError(_ message: String) {
    FileHandle.standardError.write(Data((message + "\n").utf8))
}

func fail(_ message: String) -> Never {
    writeError(message)
    exit(1)
}

func requestAccess(_ store: EKEventStore) {
    let semaphore = DispatchSemaphore(value: 0)
    var granted = false
    var accessError: Error?
    store.requestFullAccessToReminders { allowed, error in
        granted = allowed
        accessError = error
        semaphore.signal()
    }
    semaphore.wait()
    if let accessError {
        fail(accessError.localizedDescription)
    }
    guard granted else { fail("Full access to Reminders was denied.") }
}

func findCalendar(_ list: String, in store: EKEventStore) -> EKCalendar? {
    store.calendars(for: .reminder).first { $0.title == list }
}

func resolveCalendars(_ lists: [String], in store: EKEventStore) -> [EKCalendar] {
    checkLists(lists)
    var seen = Set<String>()
    return lists.filter { seen.insert($0).inserted }.map { list in
        let matches = store.calendars(for: .reminder).filter { $0.title == list }
        guard matches.count == 1 else { fail("\(list.debugDescription) matched \(matches.count) lists.") }
        return matches[0]
    }
}

func planLists(_ path: String) -> ([String], Set<String>) {
    guard let data = FileManager.default.contents(atPath: path), let text = String(data: data, encoding: .utf8) else {
        fail("Could not read \(path).")
    }
    guard let plan = try? JSONDecoder().decode(PlanLists.self, from: data),
        let key = text.range(of: "\"lists\""),
        let open = text[key.upperBound...].firstIndex(of: "{"),
        let close = text[open...].firstIndex(of: "}")
    else { fail("\(path) must contain lists and protected_lists.") }
    let body = String(text[open...close])
    func position(_ category: String) -> Int {
        let pattern = "\"" + NSRegularExpression.escapedPattern(for: category) + "\"\\s*:"
        guard let found = body.range(of: pattern, options: .regularExpression) else { return Int.max }
        return body.distance(from: body.startIndex, to: found.lowerBound)
    }
    let names = plan.lists.keys.sorted { position($0) < position($1) }.compactMap { plan.lists[$0] }
    return (names, plan.protected_lists)
}

func checkLists(_ names: [String]) {
    guard !names.isEmpty else { fail("No reminder lists selected.") }
    if let name = names.first(where: protectedLists.contains) {
        fail("Refusing to touch the protected list \(name.debugDescription).")
    }
}

func listNames(_ args: [String]) -> [String] {
    if args.first == "--plan" {
        guard args.count == 2 else { fail(usage) }
        return plannedLists
    }
    guard !args.isEmpty, !args.contains("--plan") else { fail(usage) }
    return args
}

func fetchReminders(_ calendars: [EKCalendar], from store: EKEventStore) -> [EKReminder] {
    let semaphore = DispatchSemaphore(value: 0)
    var result: [EKReminder]?
    store.fetchReminders(matching: store.predicateForReminders(in: calendars)) { reminders in
        result = reminders
        semaphore.signal()
    }
    semaphore.wait()
    guard let result else { fail("Could not fetch reminders from \(calendars.map(\.title)).") }
    return result
}

func dueDate(of reminder: EKReminder) -> String? {
    guard let date = reminder.dueDateComponents,
        let year = date.year, let month = date.month, let day = date.day
    else { return nil }
    return String(format: "%04ld-%02ld-%02ld", year, month, day)
}

func dueDateComponents<Text: StringProtocol>(_ text: Text) -> DateComponents? {
    let date = text.split(separator: "-", omittingEmptySubsequences: false)
    guard date.count == 3,
        let year = Int(date[0]), let month = Int(date[1]), let day = Int(date[2])
    else { return nil }
    return DateComponents(calendar: Calendar(identifier: .gregorian), year: year, month: month, day: day)
}

func add(_ list: String, path: String, store: EKEventStore) throws {
    let text = try String(contentsOfFile: path, encoding: .utf8)
    let rows = text.split { $0 == "\n" || $0 == "\r\n" || $0 == "\r" }
    var parsedRows: [(title: String, notes: String, due: DateComponents, list: String)] = []
    for (index, row) in rows.enumerated() {
        let fields = row.split(separator: "\t", omittingEmptySubsequences: false)
        guard fields.count == 3 || fields.count == 4 else { fail("TSV row \(index + 1) must have three or four fields.") }
        guard let due = dueDateComponents(fields[0]) else {
            fail("Invalid due date in TSV row \(index + 1).")
        }

        let title = String(fields[1])
        let notes = fields[2].replacingOccurrences(of: "\\n", with: "\n")
        let target = fields.count == 4 && !fields[3].isEmpty ? String(fields[3]) : list
        parsedRows.append((title, notes, due, target))
    }

    let names = [list] + parsedRows.map(\.list)
    let calendars = resolveCalendars(names, in: store)
    var created: [(EKReminder, String, String, String)] = []
    for (title, notes, due, target) in parsedRows {
        let reminder = EKReminder(eventStore: store)
        reminder.calendar = calendars.first { $0.title == target }
        reminder.title = title
        reminder.notes = notes
        reminder.dueDateComponents = due
        try store.save(reminder, commit: false)
        created.append((reminder, dueDate(of: reminder) ?? "", title, target))
    }
    try store.commit()
    for (reminder, date, title, target) in created {
        print([reminder.calendarItemIdentifier, date, title, target].joined(separator: "\t"))
    }
}

func createList(_ name: String, like list: String, store: EKEventStore) throws {
    checkLists([name, list])
    guard findCalendar(name, in: store) == nil else { fail("create-list: a list named \(name.debugDescription) already exists.") }
    let model = resolveCalendars([list], in: store)[0]
    let calendar = EKCalendar(for: .reminder, eventStore: store)
    calendar.title = name
    calendar.source = model.source
    try store.saveCalendar(calendar, commit: true)
    print(calendar.calendarIdentifier)
}

func show(_ reminders: [EKReminder]) {
    let rows = reminders.map { reminder in
        (date: dueDate(of: reminder), title: reminder.title ?? "", reminder: reminder)
    }.sorted { first, second in
        if first.date == second.date {
            if first.title == second.title { return first.reminder.calendar.title < second.reminder.calendar.title }
            return first.title < second.title
        }
        guard let firstDate = first.date else { return false }
        guard let secondDate = second.date else { return true }
        return firstDate < secondDate
    }

    let timestamp = ISO8601DateFormatter()
    timestamp.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    for (date, title, reminder) in rows {
        let notes = (reminder.notes ?? "")
            .split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
            .joined(separator: "\\n")
            .replacingOccurrences(of: "\t", with: " ")
        let completed = reminder.isCompleted ? "1" : "0"
        let created = reminder.creationDate.map(timestamp.string(from:)) ?? ""
        let completedAt = reminder.completionDate.map(timestamp.string(from:)) ?? ""
        print([reminder.calendarItemIdentifier, date ?? "", completed, title, notes, created, reminder.calendar.title, completedAt].joined(separator: "\t"))
    }
}

func renameList(_ list: String, to newName: String, store: EKEventStore) throws {
    checkLists([list, newName])
    let matches = store.calendars(for: .reminder).filter { $0.title == list }
    guard matches.count == 1 else { fail("rename-list: \(list.debugDescription) matched \(matches.count) lists.") }
    guard findCalendar(newName, in: store) == nil else { fail("rename-list: a list named \(newName.debugDescription) already exists.") }
    matches[0].title = newName
    try store.saveCalendar(matches[0], commit: true)
    print(newName)
}

func update(_ lists: [String], store: EKEventStore) throws {
    let input = FileHandle.standardInput.readDataToEndOfFile()
    let changes = try JSONDecoder().decode([Update].self, from: input)
    let calendars = resolveCalendars(lists, in: store)
    let reminders = fetchReminders(calendars, from: store)
    let prefix = "x-apple-reminder://"
    var resolved: [(Update, EKReminder, EKCalendar?)] = []

    for (index, change) in changes.enumerated() {
        let matches: [EKReminder]
        let selector: String
        if let id = change.id {
            let identifier = id.hasPrefix(prefix) ? String(id.dropFirst(prefix.count)) : id
            matches = reminders.filter { $0.calendarItemIdentifier == identifier }
            selector = "id \(id.debugDescription)"
        } else if let name = change.name {
            matches = reminders.filter {
                $0.title == name && (change.date == nil || dueDate(of: $0) == change.date)
            }
            selector = "name \(name.debugDescription)" + (change.date.map { " on \($0)" } ?? "")
        } else {
            matches = []
            selector = "missing id or name"
        }
        let target = change.list.flatMap { name in calendars.first { $0.title == name } }
        if change.delete == true && change.id == nil {
            writeError("Update \(index + 1) (\(selector)) can delete only when selected by id.")
        } else if let newDate = change.newDate, dueDateComponents(newDate) == nil {
            writeError("Update \(index + 1) (\(selector)) has an invalid newDate \(newDate.debugDescription).")
        } else if let name = change.list, target == nil {
            writeError("Update \(index + 1) (\(selector)) moves to \(name.debugDescription), which is not one of the given lists.")
        } else if matches.count == 1 {
            resolved.append((change, matches[0], target))
        } else {
            writeError("Update \(index + 1) (\(selector)) matched \(matches.count) reminders.")
        }
    }
    guard resolved.count == changes.count else { exit(1) }

    for (change, reminder, target) in resolved {
        if change.delete == true {
            try store.remove(reminder, commit: false)
            continue
        }
        if let newName = change.newName { reminder.title = newName }
        if let newDate = change.newDate { reminder.dueDateComponents = dueDateComponents(newDate) }
        if let body = change.body { reminder.notes = body }
        if let completed = change.completed { reminder.isCompleted = completed }
        if let target { reminder.calendar = target }
        try store.save(reminder, commit: false)
    }
    try store.commit()
    print(resolved.count)
}

let args = Array(CommandLine.arguments.dropFirst())
let explicitPlan = args.count == 3 && ["dates", "show", "update"].contains(args[0]) && args[1] == "--plan"
let planPath = explicitPlan ? args[2] : URL(fileURLWithPath: CommandLine.arguments[0])
    .deletingLastPathComponent().appendingPathComponent("plan.json").path
let (plannedLists, protectedLists) = planLists(planPath)
checkLists(plannedLists)

do {
    let store = EKEventStore()
    requestAccess(store)
    switch (args.first, args.count) {
    case ("lists", 1):
        for calendar in store.calendars(for: .reminder) where !protectedLists.contains(calendar.title) {
            print(calendar.title)
        }
    case ("dates", _):
        let calendars = resolveCalendars(listNames(Array(args.dropFirst())), in: store)
        for date in fetchReminders(calendars, from: store).compactMap(dueDate(of:)) {
            print(date)
        }
    case ("add", 3):
        try add(args[1], path: args[2], store: store)
    case ("show", _):
        let calendars = resolveCalendars(listNames(Array(args.dropFirst())), in: store)
        show(fetchReminders(calendars, from: store))
    case ("update", _):
        try update(listNames(Array(args.dropFirst())), store: store)
    case ("create-list", 4) where args[2] == "--like":
        try createList(args[1], like: args[3], store: store)
    case ("rename-list", 3):
        try renameList(args[1], to: args[2], store: store)
    default:
        fail(usage)
    }
} catch {
    fail(error.localizedDescription)
}
