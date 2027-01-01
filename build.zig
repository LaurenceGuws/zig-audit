//! Builds and verifies the zig-audit command-line checker.

const std = @import("std");

/// Defines zig-audit build, test, and self-audit steps.
pub fn build(b: *std.Build) void {
    // Distribution is one portable executable per architecture, never the builder's native ISA.
    const default_target: std.Target.Query = if (@import("builtin").target.cpu.arch == .x86_64)
        .{ .cpu_model = .baseline }
    else
        .{};
    const target = b.standardTargetOptions(.{ .default_target = default_target });
    const optimize = b.standardOptimizeOption(.{});
    if (target.result.cpu.arch == .x86_64 and optimize != .debug) {
        const portable_cpu = switch (target.query.cpu_model) {
            .baseline => true,
            .determined_by_arch_os => target.query.cpu_arch != null,
            else => false,
        };
        if (!portable_cpu or !target.query.cpu_features_add.isEmpty()) {
            // zig-audit: acknowledge panic
            // reason: A release artifact targeting native builder CPU features can SIGILL on another Fleet node.
            @panic("zig-audit release requires baseline x86_64 CPU; use -Dcpu=baseline");
        }
    }
    const strip = b.option(bool, "strip", "Strip executable debug information") orelse (optimize != .debug);
    // Optimized LLVM builds produce compact portable release artifacts.
    // Keep the fast self-hosted compiler for local x86_64 Debug builds.
    const self_hosted = target.result.cpu.arch == .x86_64 and optimize == .debug;

    const cli = b.dependency("cli_mod", .{ .target = target, .optimize = optimize }).module("cli");
    const module = b.createModule(.{
        .root_source_file = b.path("src/main.zig"),
        .target = target,
        .optimize = optimize,
        .strip = strip,
        .imports = &.{.{ .name = "cli", .module = cli }},
    });
    const executable = b.addExecutable(.{
        .name = "zig-audit",
        .root_module = module,
        .use_llvm = !self_hosted,
        .use_lld = !self_hosted,
    });
    b.installArtifact(executable);

    const tests = b.addTest(.{
        .root_module = b.createModule(.{
            .root_source_file = b.path("src/main.zig"),
            .target = target,
            .optimize = optimize,
            .imports = &.{.{ .name = "cli", .module = cli }},
        }),
        .use_llvm = !self_hosted,
        .use_lld = !self_hosted,
    });

    const run_tests = b.addRunArtifact(tests);

    b.step("test-unit", "Run only the Zig unit tests").dependOn(&run_tests.step);
    const test_step = b.step("test", "Run Zig tests and Python CLI and installer contracts");
    test_step.dependOn(&run_tests.step);

    const cli_contract = b.addSystemCommand(&.{"python3"});
    cli_contract.addFileArg(b.path("tests/cli.py"));
    cli_contract.addArtifactArg(executable);
    cli_contract.setName("zig-audit CLI contract");

    const install_contract = b.addSystemCommand(&.{"python3"});
    install_contract.addFileArg(b.path("tests/install.py"));
    install_contract.setName("zig-audit package/install lifecycle");

    test_step.dependOn(&cli_contract.step);
    test_step.dependOn(&install_contract.step);

    const shell_completion = b.addSystemCommand(&.{ "python3", "-B" });
    shell_completion.addFileArg(b.path("tests/native_completion.py"));
    shell_completion.addArtifactArg(executable);
    shell_completion.setCwd(b.path("."));
    b.step("native-completion-test", "Qualify generated registration in five installed native shells").dependOn(&shell_completion.step);

    const check = b.step("check", "Compile, test, and audit zig-audit");
    check.dependOn(&executable.step);
    check.dependOn(test_step);
    if (optimize == .safe and strip and target.result.cpu.arch == .x86_64 and target.result.os.tag == .linux) {
        const footprint = b.addSystemCommand(&.{ "python3", "-B" });
        footprint.addFileArg(b.path("tests/release_footprint.py"));
        footprint.addArtifactArg(executable);
        footprint.setName("zig-audit portable release footprint");
        check.dependOn(&footprint.step);
    }

    const audit = b.addRunArtifact(executable);
    audit.addArg("check");
    audit.setCwd(b.path("."));
    check.dependOn(&audit.step);
}
