"""CLI interface for git-chronicle."""

import click
from pathlib import Path
from datetime import datetime
from typing import Optional

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from rich import box

from .database import ChronicleDB
from .indexer import Indexer

console = Console()


def parse_date(date_str: Optional[str]) -> Optional[datetime]:
    """Parse a date string into datetime."""
    if not date_str:
        return None
    try:
        return datetime.fromisoformat(date_str)
    except ValueError:
        try:
            return datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            raise click.BadParameter(f"Invalid date format: {date_str}")


@click.group()
@click.version_option()
def main():
    """git-chronicle: Index your git history into a searchable database with analytics."""
    pass


@main.command()
@click.argument("path", type=click.Path(exists=True), default=".")
@click.option("--db", "db_path", type=click.Path(), help="Database file path")
@click.option("--since", help="Only index commits after this date (YYYY-MM-DD)")
@click.option("--branch", help="Branch to index (default: current branch)")
@click.option("--all", "all_branches", is_flag=True, help="Index all branches")
def index(path: str, db_path: Optional[str], since: Optional[str], branch: Optional[str], all_branches: bool):
    """Index a git repository into the chronicle database."""
    repo_path = Path(path).resolve()
    
    # Verify it's a git repo
    if not (repo_path / ".git").exists():
        console.print(f"[red]Error:[/red] {repo_path} is not a git repository")
        raise SystemExit(1)
    
    # Setup database
    db_file = Path(db_path) if db_path else repo_path / ".git-chronicle.db"
    db = ChronicleDB(db_file)
    db.init_schema()
    
    indexer = Indexer(db)
    since_date = parse_date(since)
    
    console.print(f"\n[bold]Indexing repository:[/bold] {repo_path}")
    if since_date:
        console.print(f"[dim]Since: {since_date.date()}[/dim]")
    if branch:
        console.print(f"[dim]Branch: {branch}[/dim]")
    elif all_branches:
        console.print("[dim]Indexing all branches[/dim]")
    
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        console=console
    ) as progress:
        task = progress.add_task("Indexing commits...", total=None)
        
        def update_progress(current, total):
            progress.update(task, completed=current, total=total)
        
        stats = indexer.index_repository(
            repo_path,
            branch=branch,
            all_branches=all_branches,
            since=since_date,
            progress_callback=update_progress
        )
    
    console.print()
    console.print(Panel(
        f"[green]Indexed:[/green] {stats['commits_indexed']} commits\n"
        f"[yellow]Skipped:[/yellow] {stats['commits_skipped']} (already indexed)\n"
        f"[blue]Files:[/blue] {stats['files_indexed']} file changes\n"
        f"[cyan]Authors:[/cyan] {stats['authors_found']} contributors",
        title="Indexing Complete",
        box=box.ROUNDED
    ))
    console.print(f"\n[dim]Database: {db_file}[/dim]")


@main.command()
@click.argument("query")
@click.option("--author", help="Filter by author name or email")
@click.option("--since", help="Commits after this date (YYYY-MM-DD)")
@click.option("--until", help="Commits before this date (YYYY-MM-DD)")
@click.option("--files", help="Filter by files changed (glob pattern)")
@click.option("--limit", default=20, help="Max results (default: 20)")
@click.option("--db", "db_path", type=click.Path(exists=True), help="Database file path")
def search(query: str, author: Optional[str], since: Optional[str], until: Optional[str], 
           files: Optional[str], limit: int, db_path: Optional[str]):
    """Search indexed commits by message."""
    db_file = Path(db_path) if db_path else Path.cwd() / ".git-chronicle.db"
    
    if not db_file.exists():
        console.print("[red]Error:[/red] No database found. Run 'git-chronicle index' first.")
        raise SystemExit(1)
    
    db = ChronicleDB(db_file)
    
    results = db.search_commits(
        query=query,
        author=author,
        since=parse_date(since),
        until=parse_date(until),
        files=files,
        limit=limit
    )
    
    if not results:
        console.print(f"[yellow]No commits found matching:[/yellow] {query}")
        return
    
    console.print(f"\n[bold]Search results for:[/bold] {query}\n")
    
    for commit in results:
        date_str = commit['authored_at'][:10] if commit['authored_at'] else "unknown"
        console.print(f"[yellow]{commit['hash'][:8]}[/yellow] {date_str} [cyan]{commit['author_name']}[/cyan]")
        console.print(f"  {commit['message'].split(chr(10))[0][:80]}")
        console.print(f"  [green]+{commit['additions']}[/green] [red]-{commit['deletions']}[/red]")
        console.print()


@main.group()
def stats():
    """Generate statistics about the repository."""
    pass


@stats.command("contributors")
@click.option("--top", default=10, help="Show top N contributors (default: 10)")
@click.option("--metric", type=click.Choice(["commits", "additions", "deletions"]), 
              default="commits", help="Sort by metric")
@click.option("--db", "db_path", type=click.Path(exists=True), help="Database file path")
def stats_contributors(top: int, metric: str, db_path: Optional[str]):
    """Show contributor statistics."""
    db_file = Path(db_path) if db_path else Path.cwd() / ".git-chronicle.db"
    
    if not db_file.exists():
        console.print("[red]Error:[/red] No database found. Run 'git-chronicle index' first.")
        raise SystemExit(1)
    
    db = ChronicleDB(db_file)
    contributors = db.get_contributor_stats(top=top, metric=metric)
    
    if not contributors:
        console.print("[yellow]No contributor data found.[/yellow]")
        return
    
    table = Table(title=f"Contributor Statistics (by {metric})", box=box.ROUNDED)
    table.add_column("Rank", style="dim", width=4)
    table.add_column("Author", style="cyan")
    table.add_column("Commits", justify="right", style="yellow")
    table.add_column("Additions", justify="right", style="green")
    table.add_column("Deletions", justify="right", style="red")
    table.add_column("Last Commit", style="dim")
    
    for i, c in enumerate(contributors, 1):
        last_commit = c['last_commit'][:10] if c['last_commit'] else "unknown"
        table.add_row(
            str(i),
            c['name'],
            str(c['commit_count']),
            f"+{c['total_additions'] or 0:,}",
            f"-{c['total_deletions'] or 0:,}",
            last_commit
        )
    
    console.print()
    console.print(table)


@stats.command("hotspots")
@click.option("--top", default=20, help="Show top N files (default: 20)")
@click.option("--since", help="Only consider commits after this date")
@click.option("--db", "db_path", type=click.Path(exists=True), help="Database file path")
def stats_hotspots(top: int, since: Optional[str], db_path: Optional[str]):
    """Show most frequently changed files (hotspots)."""
    db_file = Path(db_path) if db_path else Path.cwd() / ".git-chronicle.db"
    
    if not db_file.exists():
        console.print("[red]Error:[/red] No database found. Run 'git-chronicle index' first.")
        raise SystemExit(1)
    
    db = ChronicleDB(db_file)
    hotspots = db.get_file_hotspots(top=top, since=parse_date(since))
    
    if not hotspots:
        console.print("[yellow]No file change data found.[/yellow]")
        return
    
    table = Table(title="File Hotspots (Most Changed)", box=box.ROUNDED)
    table.add_column("Rank", style="dim", width=4)
    table.add_column("File", style="cyan")
    table.add_column("Changes", justify="right", style="yellow")
    table.add_column("Additions", justify="right", style="green")
    table.add_column("Deletions", justify="right", style="red")
    table.add_column("Last Modified", style="dim")
    
    for i, f in enumerate(hotspots, 1):
        last_mod = f['last_modified'][:10] if f['last_modified'] else "unknown"
        table.add_row(
            str(i),
            f['file_path'][:50] + ("..." if len(f['file_path']) > 50 else ""),
            str(f['change_count']),
            f"+{f['total_additions'] or 0:,}",
            f"-{f['total_deletions'] or 0:,}",
            last_mod
        )
    
    console.print()
    console.print(table)


@stats.command("timeline")
@click.option("--period", type=click.Choice(["daily", "weekly", "monthly"]), 
              default="weekly", help="Group by period")
@click.option("--author", help="Filter to specific author")
@click.option("--db", "db_path", type=click.Path(exists=True), help="Database file path")
def stats_timeline(period: str, author: Optional[str], db_path: Optional[str]):
    """Show activity timeline."""
    db_file = Path(db_path) if db_path else Path.cwd() / ".git-chronicle.db"
    
    if not db_file.exists():
        console.print("[red]Error:[/red] No database found. Run 'git-chronicle index' first.")
        raise SystemExit(1)
    
    db = ChronicleDB(db_file)
    timeline = db.get_activity_timeline(period=period, author=author)
    
    if not timeline:
        console.print("[yellow]No activity data found.[/yellow]")
        return
    
    title = f"Activity Timeline ({period})"
    if author:
        title += f" - {author}"
    
    table = Table(title=title, box=box.ROUNDED)
    table.add_column("Period", style="cyan")
    table.add_column("Commits", justify="right", style="yellow")
    table.add_column("Authors", justify="right", style="blue")
    table.add_column("Additions", justify="right", style="green")
    table.add_column("Deletions", justify="right", style="red")
    table.add_column("Activity", style="dim")
    
    max_commits = max(t['commit_count'] for t in timeline) if timeline else 1
    
    for t in timeline:
        bar_len = int((t['commit_count'] / max_commits) * 20)
        bar = "█" * bar_len + "░" * (20 - bar_len)
        table.add_row(
            t['period'],
            str(t['commit_count']),
            str(t['author_count']),
            f"+{t['additions'] or 0:,}",
            f"-{t['deletions'] or 0:,}",
            bar
        )
    
    console.print()
    console.print(table)


@stats.command("velocity")
@click.option("--days", default=30, help="Analysis period in days (default: 30)")
@click.option("--db", "db_path", type=click.Path(exists=True), help="Database file path")
def stats_velocity(days: int, db_path: Optional[str]):
    """Show code velocity metrics."""
    db_file = Path(db_path) if db_path else Path.cwd() / ".git-chronicle.db"
    
    if not db_file.exists():
        console.print("[red]Error:[/red] No database found. Run 'git-chronicle index' first.")
        raise SystemExit(1)
    
    db = ChronicleDB(db_file)
    velocity = db.get_velocity_stats(days=days)
    
    if not velocity or not velocity.get('total_commits'):
        console.print(f"[yellow]No activity in the last {days} days.[/yellow]")
        return
    
    console.print()
    console.print(Panel(
        f"[bold]Commits:[/bold] {velocity['total_commits']:,}\n"
        f"[bold]Active Authors:[/bold] {velocity['active_authors']}\n"
        f"[bold]Lines Added:[/bold] [green]+{velocity['total_additions'] or 0:,}[/green]\n"
        f"[bold]Lines Removed:[/bold] [red]-{velocity['total_deletions'] or 0:,}[/red]\n"
        f"[bold]Files Changed:[/bold] {velocity['total_files_changed'] or 0:,}\n"
        f"[bold]Avg Changes/Commit:[/bold] {velocity['avg_changes_per_commit'] or 0:.1f} lines",
        title=f"Code Velocity (Last {days} Days)",
        box=box.ROUNDED
    ))


@main.command()
@click.option("--format", "output_format", type=click.Choice(["text", "json"]), 
              default="text", help="Output format")
@click.option("--db", "db_path", type=click.Path(exists=True), help="Database file path")
def report(output_format: str, db_path: Optional[str]):
    """Generate a comprehensive project report."""
    import json
    
    db_file = Path(db_path) if db_path else Path.cwd() / ".git-chronicle.db"
    
    if not db_file.exists():
        console.print("[red]Error:[/red] No database found. Run 'git-chronicle index' first.")
        raise SystemExit(1)
    
    db = ChronicleDB(db_file)
    
    summary = db.get_summary()
    contributors = db.get_contributor_stats(top=5)
    hotspots = db.get_file_hotspots(top=10)
    velocity_30d = db.get_velocity_stats(days=30)
    velocity_7d = db.get_velocity_stats(days=7)
    
    if output_format == "json":
        report_data = {
            "summary": summary,
            "top_contributors": contributors,
            "file_hotspots": hotspots,
            "velocity_30d": velocity_30d,
            "velocity_7d": velocity_7d
        }
        console.print(json.dumps(report_data, indent=2, default=str))
        return
    
    # Text format
    console.print()
    console.print(Panel("[bold]Git Chronicle Report[/bold]", box=box.DOUBLE))
    
    # Summary
    console.print("\n[bold underline]Repository Summary[/bold underline]")
    if summary.get('total_commits'):
        console.print(f"  Total Commits: {summary['total_commits']:,}")
        console.print(f"  Total Contributors: {summary['total_authors']}")
        console.print(f"  First Commit: {summary['first_commit'][:10] if summary['first_commit'] else 'N/A'}")
        console.print(f"  Last Commit: {summary['last_commit'][:10] if summary['last_commit'] else 'N/A'}")
        console.print(f"  Total Lines Added: [green]+{summary['total_additions'] or 0:,}[/green]")
        console.print(f"  Total Lines Removed: [red]-{summary['total_deletions'] or 0:,}[/red]")
    
    # Velocity
    console.print("\n[bold underline]Recent Activity[/bold underline]")
    if velocity_7d.get('total_commits'):
        console.print(f"  Last 7 days: {velocity_7d['total_commits']} commits by {velocity_7d['active_authors']} authors")
    if velocity_30d.get('total_commits'):
        console.print(f"  Last 30 days: {velocity_30d['total_commits']} commits by {velocity_30d['active_authors']} authors")
    
    # Top Contributors
    console.print("\n[bold underline]Top Contributors[/bold underline]")
    for i, c in enumerate(contributors[:5], 1):
        console.print(f"  {i}. {c['name']} - {c['commit_count']} commits")
    
    # Hotspots
    console.print("\n[bold underline]File Hotspots[/bold underline]")
    for i, f in enumerate(hotspots[:5], 1):
        console.print(f"  {i}. {f['file_path'][:40]} - {f['change_count']} changes")
    
    console.print()


if __name__ == "__main__":
    main()
