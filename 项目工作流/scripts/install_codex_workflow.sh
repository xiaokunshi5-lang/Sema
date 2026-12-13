#!/usr/bin/env bash
set -euo pipefail

pack_name='项目工作流'
project_root=$(pwd -P)
pack_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
if [ "$#" -ne 0 ] || [ "$pack_dir" != "${project_root%/}/$pack_name" ] \
    || [ -L "$pack_name" ] || [ -L "$pack_name/scripts" ] || [ -L "${BASH_SOURCE[0]}" ]; then
    printf '%s\n' '请将「项目工作流」整个复制到项目根目录，到该根目录运行以下命令：' \
        '  bash "./项目工作流/scripts/install_codex_workflow.sh"' >&2
    exit 1
fi
for path in 'scripts/init_project_contract.sh' 'scripts/contract_check.sh' 'scripts/diff_risk_check.sh' '核心守则.md' '工程交付手册.md' '项目契约模板.md'; do
    if [ ! -f "$pack_dir/$path" ] || [ -L "$pack_dir/$path" ]; then
        printf '工作流包缺少可用的项目文件：%s\n' "$path" >&2
        exit 1
    fi
done

# 同一个项目的两次接入不能同时修改规则。
lock_dir='.codex-workflow-install.lock'
if ! mkdir "$lock_dir" 2>/dev/null; then
    printf '无法建立接入锁 %s。请检查写入权限或等待另一次接入结束。\n' "$lock_dir" >&2
    exit 1
fi
trap 'rmdir "$lock_dir"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# 按字节保留现有规则，支持中英文路径、原文件没有末尾换行和 CRLF。
perl - "$pack_dir" <<'PERL'
use strict;
use warnings;
use File::Temp qw(tempfile);

my ($pack_dir) = @ARGV;
my $start = '<!-- BEGIN CODEX PROJECT WORKFLOW -->';
my $end   = '<!-- END CODEX PROJECT WORKFLOW -->';
my $entry = '接到或继续本项目任务时，先实际打开项目根目录下的 `项目工作流/核心守则.md`，按它的风险×工作量分级与 1-Hop 路由选择手册、机械门禁与任务交接。以当前项目的真实代码与 L1 契约为准。';
my $legacy_entry = '接到或继续本项目任务时，先实际打开项目根目录下的 `项目工作流/遇到什么任务就看什么.md`，按它选择文档、检查与任务交接。以当前项目的规则和事实为准。';
my $override = 'AGENTS.override.md';
my $base = 'AGENTS.md';

sub fail { die "接入未完成：$_[0]\n"; }

sub check_path {
    my ($path, $is_dir) = @_;
    fail("$path 是符号链接，请检查它指向的位置。") if -l $path;
    return unless -e $path;
    fail("$path 的类型不符合接入需要。") if $is_dir ? !-d $path : !-f $path;
}

sub read_rule {
    my ($path) = @_;
    check_path($path, 0);
    return undef unless -e $path;
    open my $file, '<:raw', $path or fail("无法读取 $path: $!");
    local $/;
    my $text = <$file> // '';
    close $file or fail("无法关闭 $path: $!");
    return $text;
}

sub blocks_for {
    my ($eol, $body_entry) = @_;
    $body_entry //= $entry;
    return join($eol, $start, '## 本项目工作流', '', $body_entry, $end, '');
}

sub without_owned_block {
    my ($path, $text) = @_;
    return ($text, 0, $text) unless defined $text;
    my $starts = () = $text =~ /\Q$start\E/g;
    my $ends   = () = $text =~ /\Q$end\E/g;
    return ($text, 0, $text) if $starts == 0 && $ends == 0;
    if ($starts == 1 && $ends == 1) {
        for my $eol ("\r\n", "\n") {
            my $block = blocks_for($eol, $entry);
            my $clean = $text;
            # 接入时添加的两次换行也属于接入段。其余字节维持原样。
            return ($clean, 1, $text) if $clean =~ s/(?:\A|\Q$eol$eol\E)\Q$block\E//;
        }
        for my $eol ("\r\n", "\n") {
            my $legacy_block = blocks_for($eol, $legacy_entry);
            my $v2_block     = blocks_for($eol, $entry);
            my $clean = $text;
            if ($clean =~ s/(?:\A|\Q$eol$eol\E)\Q$legacy_block\E//) {
                my $upgraded = $text;
                $upgraded =~ s/\Q$legacy_block\E/$v2_block/;
                return ($clean, 2, $upgraded);
            }
        }
    }
    fail("$path 的接入标记不完整、重复或内容已被编辑，请检查该段后重试。");
}

sub replace_rule {
    my ($path, $original, $content) = @_;
    my ($file, $tmp_path) = tempfile('.codex-workflow.XXXXXX', DIR => '.', UNLINK => 1);
    binmode $file, ':raw' or fail("无法准备 $path: $!");
    print {$file} $content or fail("无法写入 $path: $!");
    close $file or fail("无法保存 $path: $!");
    my $current = read_rule($path);
    my $unchanged = defined($original) ? defined($current) && $current eq $original : !defined($current);
    fail("$path 在接入过程中有其他改动，请重试。") unless $unchanged;
    my $mode = defined($original) ? (stat($path))[2] & 0777 : 0666 & ~umask();
    chmod $mode, $tmp_path or fail("无法设置 $path 的权限: $!");
    rename $tmp_path, $path or fail("无法更新 $path: $!");
}

check_path($_, 1) for ('.agents', '.agents/decisions', '.agents/fitness');
check_path($_, 0) for ('.agents/.gitignore', '.agents/PROJECT_CONTRACT.md', '.agents/workflow.config');
my %original = map { $_ => read_rule($_) } ($base, $override);
# 已有覆盖文件时使用它，空白文件也可能遮住同级 AGENTS.md。
my ($active, $inactive) = defined($original{$override}) ? ($override, $base) : ($base, $override);
my (undef, $active_status, $active_upgraded) = without_owned_block($active, $original{$active});
my ($inactive_clean, $inactive_status) = without_owned_block($inactive, $original{$inactive});
my $needs_active_write = ($active_status != 1);
my $has_inactive_block = ($inactive_status != 0);
for my $path (($needs_active_write ? ($active) : ()), ($has_inactive_block ? ($inactive) : ())) {
    fail("$path 不可写。") if defined($original{$path}) && !-w $path;
}

local $ENV{WORKFLOW_PACK_DIR} = $pack_dir;
system('bash', "$pack_dir/scripts/init_project_contract.sh") == 0
    or fail('项目规则和检查配置未初始化，请看上方提示。');

if ($active_status == 0) {
    my $existing = $original{$active} // '';
    my $eol = $existing =~ /\r\n/ ? "\r\n" : "\n";
    my $entry_text = $existing . (length($existing) ? $eol . $eol : '') . blocks_for($eol, $entry);
    replace_rule($active, $original{$active}, $entry_text);
} elsif ($active_status == 2) {
    replace_rule($active, $original{$active}, $active_upgraded);
}
replace_rule($inactive, $original{$inactive}, $inactive_clean) if $has_inactive_block;
my $installed = read_rule($active);
if (length($installed) > 32 * 1024) {
    print STDERR "提示：$active 超过 Codex 默认指引预算，接入段可能未被加载。请先精简该文件，再开新聊天。\n";
}
print "Codex 项目入口已就绪（$active）。请从当前项目根目录打开新聊天。\n";
PERL
