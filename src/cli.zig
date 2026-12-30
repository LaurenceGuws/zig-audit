//! Zig Audit's public grammar and compatibility projection. No audit execution.
const std = @import("std");
const cli = @import("cli");

/// Default config path, relative to the invoking directory.
pub const default_config_path = ".zig-audit.json";

/// Preserve native argv admission without a new artificial CLI token/byte limit.
pub const limits: cli.Limits = .{ .tokens = std.math.maxInt(usize), .bytes = std.math.maxInt(usize) };

/// Product-owned dispatch routes.
pub const Action = enum { check, scan, accept, version, completion };
/// Shared grammar type; declaration is the sole public command catalogue.
pub const G = cli.Grammar(Action);
/// Supported shell-script generation targets.
pub const Shell = enum { bash, fish, zsh, nu, pwsh };

const config_option: cli.Option = .{
    .name = "config",
    .description = "Project config; its parent directory owns all source and baseline paths",
    .kind = .text,
    .value_name = "PATH",
    .value_syntax = .next_literal,
    .default_value = .{ .text = default_config_path },
};

/// Immutable Zig Audit command declarations.
pub const root: G.Command = .{
    .name = "zig-audit",
    .description = "Tokenizer-based Zig source policy checker",
    .version_options = &.{ "-v", "--version" },
    .children = &.{
        .{
            .name = "check",
            .description = "Audit the Git-owned Zig sources selected by project configuration. The config file's parent directory is the project root.",
            .action = .check,
            .delimiter = .forbidden,
            .help_standalone = true,
            .options = &.{
                config_option,
                .{ .name = "verbose", .short = 'v', .description = "Emit accepted acknowledgement records before summary" },
                .{ .name = "names", .description = "Compatibility spelling for default schema 2 name review" },
            },
            .examples = &.{ "zig-audit check", "zig-audit check --config /work/project/.zig-audit.json -v" },
        },
        .{
            .name = "scan",
            .description = "Explore Zig files or directories without project-policy enforcement. Paths are relative to the caller's working directory.",
            .action = .scan,
            .delimiter = .leading,
            .help_standalone = true,
            .arguments = &.{.{ .name = "PATH", .description = "Zig file or directory", .max = std.math.maxInt(usize) }},
            .examples = &.{ "zig-audit scan src build.zig", "zig-audit scan -- -generated.zig" },
        },
        .{
            .name = "accept",
            .description = "Legacy schema-1 migration command; atomically rewrite the reviewed baseline. Schema 2 rejects this command.",
            .action = .accept,
            .delimiter = .forbidden,
            .help_standalone = true,
            .options = &.{config_option},
        },
        .{
            .name = "version",
            .description = "Emit zig-audit.version/v1 JSON with checker version and stable ruleset",
            .action = .version,
            .delimiter = .forbidden,
            .help_standalone = true,
            .examples = &.{ "zig-audit --version", "zig-audit -v" },
        },
        .{
            .name = "completion",
            .description = "Generate a sourceable shell completion script without modifying shell configuration",
            .action = .completion,
            .delimiter = .forbidden,
            .help_standalone = true,
            .arguments = &.{.{ .name = "SHELL", .description = "Shell adapter", .choices = cli.enumChoices(Shell) }},
        },
    },
};

/// Typed check arguments projected into the product's existing execution contract.
pub const CheckOptions = struct {
    config_path: []const u8 = default_config_path,
    verbose: bool = false,
    names: bool = false,
};

/// Typed legacy migration arguments.
pub const AcceptOptions = struct {
    config_path: []const u8 = default_config_path,
};

/// Product dispatch values; scan borrows its contiguous original argv tail.
pub const Command = union(enum) {
    help: G.Scope,
    version,
    scan: []const []const u8,
    check: CheckOptions,
    accept: AcceptOptions,
    completion: Shell,
};

/// Existing zig-audit.error/v1 usage details.
pub const CliFailure = struct {
    message: []const u8,
    argument: ?[]const u8 = null,
};

/// Product admission result, never a partial invocation.
pub const ParseResult = union(enum) { command: Command, failure: CliFailure };

/// Admit through cli-mod and project into existing product dispatch types.
/// Caller supplies scratch at least as large as args; the result borrows argv.
pub fn parseCommand(args: []const []const u8, scratch: []cli.Binding) ParseResult {
    const result = G.parse(&root, args, scratch, limits);
    return switch (result) {
        .help => |scope| .{ .command = .{ .help = scope } },
        .version => .{ .command = .version },
        .failure => |failure| .{ .failure = compatibilityFailure(args, failure) },
        .invoke => |call| .{ .command = switch (call.action) {
            .version => .version,
            .check => .{ .check = .{
                .config_path = call.effectiveOption("config").?.text,
                .verbose = call.option("verbose") != null,
                .names = call.option("names") != null,
            } },
            .accept => .{ .accept = .{ .config_path = call.effectiveOption("config").?.text } },
            .scan => .{ .scan = args[if (std.mem.eql(u8, args[1], "--")) @as(usize, 2) else 1..] },
            .completion => .{ .completion = call.argument(0).?.asEnum(Shell).? },
        } },
    };
}

fn equal(a: []const u8, b: []const u8) bool {
    return std.mem.eql(u8, a, b);
}

fn isHelp(arg: []const u8) bool {
    return equal(arg, "-h") or equal(arg, "--help");
}

/// Translate shared syntax failures to the established product diagnostic wording.
/// This does not admit arguments or override an invocation decision.
fn compatibilityFailure(args: []const []const u8, failure: G.Failure) CliFailure {
    const argument = if (failure.index) |index| if (index < args.len) args[index] else null else null;
    if (args.len == 0) return .{ .message = "invalid command arguments" };
    const first = args[0];
    if (isHelp(first) and args.len > 1) return .{ .message = "global help takes no arguments", .argument = args[1] };
    if (equal(first, "help")) {
        if (args.len > 2) return .{ .message = "help accepts at most one command name", .argument = args[2] };
        return .{ .message = "unknown help topic", .argument = argument };
    }
    if (equal(first, "version") or equal(first, "--version") or equal(first, "-v")) {
        return .{ .message = "version takes no arguments", .argument = if (args.len > 1) args[1] else null };
    }
    if (equal(first, "scan")) {
        if (failure.code == .missing_argument) return .{ .message = "scan requires at least one Zig file or directory", .argument = "scan" };
        const offending = if (args.len > 2 and isHelp(args[1])) args[1] else argument;
        if (failure.code == .unexpected_delimiter) return .{ .message = "place '--' immediately after scan when using dash-prefixed paths", .argument = offending };
        if (offending) |word| {
            if (std.mem.startsWith(u8, word, "-")) return .{ .message = "scan paths beginning with '-' require '--'", .argument = word };
        }
    }
    if (equal(first, "check") or equal(first, "accept")) {
        if (failure.code == .duplicate_option and std.mem.indexOfScalar(u8, argument orelse "", '=') == null) return .{
            .message = if (equal(failure.subject orelse "", "verbose")) "verbose option specified more than once" else if (equal(failure.subject orelse "", "names")) "names option specified more than once" else "config option specified more than once",
            .argument = argument,
        };
        if (failure.code == .missing_value) return .{ .message = "--config requires a path", .argument = argument };
        return .{
            .message = if (equal(first, "check")) "unknown check option or positional argument" else "unknown accept option or positional argument",
            .argument = if (args.len > 2 and isHelp(args[1])) args[1] else argument,
        };
    }
    if (equal(first, "completion")) return .{ .message = "completion requires one supported shell name", .argument = argument };
    return .{ .message = if (std.mem.startsWith(u8, first, "-")) "unknown global option" else "unknown command", .argument = first };
}

/// Generate native completion registration; never source or install the script.
pub fn writeShell(shell: Shell, writer: *std.Io.Writer) !void {
    switch (shell) {
        .bash => try cli.shell.writeBash(root.name, writer),
        .fish => try cli.shell.writeFish(root.name, writer),
        .zsh => try cli.shell.writeZsh(root.name, writer),
        .nu => try cli.shell.writeNu(root.name, writer),
        .pwsh => try cli.shell.writePwsh(root.name, writer),
    }
}

/// Resolve only the product's admitted path requests, without loading config
/// or scanning source. The caller stages and publishes the complete response.
pub fn completePaths(init: std.process.Init, scope: G.Scope, request: G.ValueRequest, records: *cli.shell.Records) !void {
    const options: cli.paths.Options = switch (request.source) {
        .option => |option| if (equal(option.name, "config"))
            .{ .include_hidden = true, .follow_symlinks = true }
        else
            return,
        .argument => if (scope.current().action == .scan)
            .{ .file_suffix = ".zig" }
        else
            return,
    };
    var matches: [cli.shell.max_records]cli.paths.Match = undefined;
    const storage = try init.arena.allocator().alloc(u8, cli.shell.max_bytes);
    const paths = try cli.paths.collect(init.io, .cwd(), request.prefix, &matches, storage, options);
    for (paths) |path| {
        if (!request.accepts(scope, path.value)) continue;
        try records.writeAttached(request.attachment, path.value, if (path.directory) "Directory" else if (options.file_suffix != null) "Zig source file" else "File");
    }
}
