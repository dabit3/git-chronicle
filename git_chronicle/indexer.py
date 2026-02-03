"""Git repository indexer for git-chronicle."""

from pathlib import Path
from typing import Optional, Callable
from datetime import datetime
import git
from git import Repo, Commit

from .database import ChronicleDB


class Indexer:
    """Index git repositories into the chronicle database."""
    
    def __init__(self, db: ChronicleDB):
        """Initialize indexer with database connection."""
        self.db = db
    
    def index_repository(
        self,
        repo_path: Path,
        branch: Optional[str] = None,
        all_branches: bool = False,
        since: Optional[datetime] = None,
        progress_callback: Optional[Callable[[int, int], None]] = None
    ) -> dict:
        """
        Index a git repository.
        
        Args:
            repo_path: Path to the git repository
            branch: Specific branch to index (default: current branch)
            all_branches: Index all branches
            since: Only index commits after this date
            progress_callback: Optional callback(indexed, total) for progress
            
        Returns:
            Dict with indexing statistics
        """
        repo = Repo(repo_path)
        repo_name = repo_path.name
        repo_id = self.db.get_or_create_repo(str(repo_path.absolute()), repo_name)
        
        stats = {
            "repo_path": str(repo_path),
            "commits_indexed": 0,
            "commits_skipped": 0,
            "files_indexed": 0,
            "authors_found": set()
        }
        
        # Determine which commits to process
        if all_branches:
            commits = list(repo.iter_commits('--all'))
        elif branch:
            commits = list(repo.iter_commits(branch))
        else:
            commits = list(repo.iter_commits())
        
        # Filter by date if specified
        if since:
            commits = [c for c in commits if datetime.fromtimestamp(c.committed_date) >= since]
        
        # Deduplicate commits (important when indexing all branches)
        seen_hashes = set()
        unique_commits = []
        for commit in commits:
            if commit.hexsha not in seen_hashes:
                seen_hashes.add(commit.hexsha)
                unique_commits.append(commit)
        commits = unique_commits
        
        total = len(commits)
        
        for i, commit in enumerate(commits):
            if progress_callback:
                progress_callback(i + 1, total)
            
            # Skip if already indexed
            if self.db.commit_exists(repo_id, commit.hexsha):
                stats["commits_skipped"] += 1
                continue
            
            # Index this commit
            self._index_commit(repo_id, commit, stats)
        
        stats["authors_found"] = len(stats["authors_found"])
        return stats
    
    def _index_commit(self, repo_id: int, commit: Commit, stats: dict):
        """Index a single commit."""
        # Get or create author
        author_id = self.db.get_or_create_author(
            commit.author.name or "Unknown",
            commit.author.email or "unknown@unknown"
        )
        stats["authors_found"].add(commit.author.email)
        
        # Get or create committer (may be different from author)
        committer_id = self.db.get_or_create_author(
            commit.committer.name or "Unknown",
            commit.committer.email or "unknown@unknown"
        )
        
        # Calculate stats
        additions = 0
        deletions = 0
        files_changed = 0
        file_changes = []
        
        try:
            # Get diff stats
            if commit.parents:
                diff = commit.parents[0].diff(commit)
            else:
                # Initial commit - diff against empty tree
                diff = commit.diff(git.NULL_TREE)
            
            for diff_item in diff:
                files_changed += 1
                
                # Determine change type
                if diff_item.new_file:
                    change_type = "A"
                elif diff_item.deleted_file:
                    change_type = "D"
                elif diff_item.renamed:
                    change_type = "R"
                else:
                    change_type = "M"
                
                # Get line stats if available
                try:
                    stats_data = commit.stats.files.get(diff_item.b_path or diff_item.a_path, {})
                    file_additions = stats_data.get("insertions", 0)
                    file_deletions = stats_data.get("deletions", 0)
                except Exception:
                    file_additions = 0
                    file_deletions = 0
                
                additions += file_additions
                deletions += file_deletions
                
                file_changes.append({
                    "file_path": diff_item.b_path or diff_item.a_path or "unknown",
                    "additions": file_additions,
                    "deletions": file_deletions,
                    "change_type": change_type
                })
        except Exception:
            # If diff fails, try to get stats another way
            try:
                for file_path, file_stats in commit.stats.files.items():
                    files_changed += 1
                    additions += file_stats.get("insertions", 0)
                    deletions += file_stats.get("deletions", 0)
                    file_changes.append({
                        "file_path": file_path,
                        "additions": file_stats.get("insertions", 0),
                        "deletions": file_stats.get("deletions", 0),
                        "change_type": "M"
                    })
            except Exception:
                pass
        
        # Insert commit
        commit_id = self.db.insert_commit(
            repo_id=repo_id,
            commit_hash=commit.hexsha,
            author_id=author_id,
            committer_id=committer_id,
            authored_at=datetime.fromtimestamp(commit.authored_date),
            committed_at=datetime.fromtimestamp(commit.committed_date),
            message=commit.message.strip(),
            additions=additions,
            deletions=deletions,
            files_changed=files_changed
        )
        
        # Insert file changes
        for fc in file_changes:
            self.db.insert_file_change(
                commit_id=commit_id,
                file_path=fc["file_path"],
                additions=fc["additions"],
                deletions=fc["deletions"],
                change_type=fc["change_type"]
            )
        
        stats["commits_indexed"] += 1
        stats["files_indexed"] += len(file_changes)
