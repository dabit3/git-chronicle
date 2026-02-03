"""Database module for git-chronicle."""

import sqlite3
from pathlib import Path
from typing import Optional, List, Dict, Any, Iterator
from datetime import datetime
from contextlib import contextmanager


class ChronicleDB:
    """SQLite database for storing git history."""
    
    DEFAULT_DB_NAME = ".git-chronicle.db"
    
    def __init__(self, db_path: Optional[Path] = None):
        """Initialize database connection."""
        self.db_path = db_path or Path.cwd() / self.DEFAULT_DB_NAME
        self._conn: Optional[sqlite3.Connection] = None
    
    @contextmanager
    def connection(self):
        """Context manager for database connection."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    
    def init_schema(self):
        """Initialize database schema."""
        with self.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS repositories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    indexed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                
                CREATE TABLE IF NOT EXISTS authors (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT UNIQUE NOT NULL
                );
                
                CREATE TABLE IF NOT EXISTS commits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repo_id INTEGER NOT NULL,
                    hash TEXT NOT NULL,
                    author_id INTEGER NOT NULL,
                    committer_id INTEGER,
                    authored_at TIMESTAMP NOT NULL,
                    committed_at TIMESTAMP NOT NULL,
                    message TEXT NOT NULL,
                    additions INTEGER DEFAULT 0,
                    deletions INTEGER DEFAULT 0,
                    files_changed INTEGER DEFAULT 0,
                    FOREIGN KEY (repo_id) REFERENCES repositories(id),
                    FOREIGN KEY (author_id) REFERENCES authors(id),
                    FOREIGN KEY (committer_id) REFERENCES authors(id),
                    UNIQUE(repo_id, hash)
                );
                
                CREATE TABLE IF NOT EXISTS file_changes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    commit_id INTEGER NOT NULL,
                    file_path TEXT NOT NULL,
                    additions INTEGER DEFAULT 0,
                    deletions INTEGER DEFAULT 0,
                    change_type TEXT,
                    FOREIGN KEY (commit_id) REFERENCES commits(id)
                );
                
                CREATE TABLE IF NOT EXISTS branches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repo_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    head_hash TEXT NOT NULL,
                    FOREIGN KEY (repo_id) REFERENCES repositories(id),
                    UNIQUE(repo_id, name)
                );
                
                CREATE INDEX IF NOT EXISTS idx_commits_repo ON commits(repo_id);
                CREATE INDEX IF NOT EXISTS idx_commits_author ON commits(author_id);
                CREATE INDEX IF NOT EXISTS idx_commits_date ON commits(authored_at);
                CREATE INDEX IF NOT EXISTS idx_commits_hash ON commits(hash);
                CREATE INDEX IF NOT EXISTS idx_file_changes_commit ON file_changes(commit_id);
                CREATE INDEX IF NOT EXISTS idx_file_changes_path ON file_changes(file_path);
                
                CREATE VIRTUAL TABLE IF NOT EXISTS commits_fts USING fts5(
                    message,
                    content='commits',
                    content_rowid='id'
                );
                
                CREATE TRIGGER IF NOT EXISTS commits_ai AFTER INSERT ON commits BEGIN
                    INSERT INTO commits_fts(rowid, message) VALUES (new.id, new.message);
                END;
                
                CREATE TRIGGER IF NOT EXISTS commits_ad AFTER DELETE ON commits BEGIN
                    INSERT INTO commits_fts(commits_fts, rowid, message) VALUES('delete', old.id, old.message);
                END;
            """)
    
    def get_or_create_repo(self, path: str, name: str) -> int:
        """Get or create a repository entry."""
        with self.connection() as conn:
            cursor = conn.execute(
                "SELECT id FROM repositories WHERE path = ?",
                (path,)
            )
            row = cursor.fetchone()
            if row:
                return row['id']
            
            cursor = conn.execute(
                "INSERT INTO repositories (path, name) VALUES (?, ?)",
                (path, name)
            )
            return cursor.lastrowid
    
    def get_or_create_author(self, name: str, email: str) -> int:
        """Get or create an author entry."""
        with self.connection() as conn:
            cursor = conn.execute(
                "SELECT id FROM authors WHERE email = ?",
                (email,)
            )
            row = cursor.fetchone()
            if row:
                return row['id']
            
            cursor = conn.execute(
                "INSERT INTO authors (name, email) VALUES (?, ?)",
                (name, email)
            )
            return cursor.lastrowid
    
    def commit_exists(self, repo_id: int, commit_hash: str) -> bool:
        """Check if a commit already exists."""
        with self.connection() as conn:
            cursor = conn.execute(
                "SELECT 1 FROM commits WHERE repo_id = ? AND hash = ?",
                (repo_id, commit_hash)
            )
            return cursor.fetchone() is not None
    
    def insert_commit(
        self,
        repo_id: int,
        commit_hash: str,
        author_id: int,
        committer_id: int,
        authored_at: datetime,
        committed_at: datetime,
        message: str,
        additions: int = 0,
        deletions: int = 0,
        files_changed: int = 0
    ) -> int:
        """Insert a commit record."""
        with self.connection() as conn:
            cursor = conn.execute(
                """INSERT INTO commits 
                   (repo_id, hash, author_id, committer_id, authored_at, committed_at, 
                    message, additions, deletions, files_changed)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (repo_id, commit_hash, author_id, committer_id, authored_at, committed_at,
                 message, additions, deletions, files_changed)
            )
            return cursor.lastrowid
    
    def insert_file_change(
        self,
        commit_id: int,
        file_path: str,
        additions: int = 0,
        deletions: int = 0,
        change_type: str = "M"
    ):
        """Insert a file change record."""
        with self.connection() as conn:
            conn.execute(
                """INSERT INTO file_changes 
                   (commit_id, file_path, additions, deletions, change_type)
                   VALUES (?, ?, ?, ?, ?)""",
                (commit_id, file_path, additions, deletions, change_type)
            )
    
    def search_commits(
        self,
        query: str,
        author: Optional[str] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        files: Optional[str] = None,
        limit: int = 20
    ) -> List[Dict[str, Any]]:
        """Search commits by message and filters."""
        with self.connection() as conn:
            sql = """
                SELECT DISTINCT c.hash, c.message, c.authored_at, c.additions, c.deletions,
                       a.name as author_name, a.email as author_email
                FROM commits c
                JOIN authors a ON c.author_id = a.id
                JOIN commits_fts fts ON fts.rowid = c.id
            """
            conditions = ["fts.message MATCH ?"]
            params: List[Any] = [query]
            
            if files:
                sql += " JOIN file_changes fc ON fc.commit_id = c.id"
                conditions.append("fc.file_path GLOB ?")
                params.append(files)
            
            if author:
                conditions.append("(a.name LIKE ? OR a.email LIKE ?)")
                params.extend([f"%{author}%", f"%{author}%"])
            
            if since:
                conditions.append("c.authored_at >= ?")
                params.append(since.isoformat())
            
            if until:
                conditions.append("c.authored_at <= ?")
                params.append(until.isoformat())
            
            sql += " WHERE " + " AND ".join(conditions)
            sql += " ORDER BY c.authored_at DESC LIMIT ?"
            params.append(limit)
            
            cursor = conn.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]
    
    def get_contributor_stats(self, top: int = 10, metric: str = "commits") -> List[Dict[str, Any]]:
        """Get contributor statistics."""
        order_by = {
            "commits": "commit_count DESC",
            "additions": "total_additions DESC",
            "deletions": "total_deletions DESC"
        }.get(metric, "commit_count DESC")
        
        with self.connection() as conn:
            cursor = conn.execute(f"""
                SELECT a.name, a.email,
                       COUNT(*) as commit_count,
                       SUM(c.additions) as total_additions,
                       SUM(c.deletions) as total_deletions,
                       MIN(c.authored_at) as first_commit,
                       MAX(c.authored_at) as last_commit
                FROM commits c
                JOIN authors a ON c.author_id = a.id
                GROUP BY a.id
                ORDER BY {order_by}
                LIMIT ?
            """, (top,))
            return [dict(row) for row in cursor.fetchall()]
    
    def get_file_hotspots(self, top: int = 20, since: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Get most frequently changed files."""
        with self.connection() as conn:
            sql = """
                SELECT fc.file_path,
                       COUNT(*) as change_count,
                       SUM(fc.additions) as total_additions,
                       SUM(fc.deletions) as total_deletions,
                       MAX(c.authored_at) as last_modified
                FROM file_changes fc
                JOIN commits c ON fc.commit_id = c.id
            """
            params: List[Any] = []
            
            if since:
                sql += " WHERE c.authored_at >= ?"
                params.append(since.isoformat())
            
            sql += """
                GROUP BY fc.file_path
                ORDER BY change_count DESC
                LIMIT ?
            """
            params.append(top)
            
            cursor = conn.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]
    
    def get_activity_timeline(
        self,
        period: str = "weekly",
        author: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Get activity grouped by time period."""
        date_format = {
            "daily": "%Y-%m-%d",
            "weekly": "%Y-W%W",
            "monthly": "%Y-%m"
        }.get(period, "%Y-W%W")
        
        with self.connection() as conn:
            sql = f"""
                SELECT strftime('{date_format}', c.authored_at) as period,
                       COUNT(*) as commit_count,
                       COUNT(DISTINCT c.author_id) as author_count,
                       SUM(c.additions) as additions,
                       SUM(c.deletions) as deletions
                FROM commits c
            """
            params: List[Any] = []
            
            if author:
                sql += """
                    JOIN authors a ON c.author_id = a.id
                    WHERE a.name LIKE ? OR a.email LIKE ?
                """
                params.extend([f"%{author}%", f"%{author}%"])
            
            sql += " GROUP BY period ORDER BY period DESC LIMIT 52"
            
            cursor = conn.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]
    
    def get_velocity_stats(self, days: int = 30) -> Dict[str, Any]:
        """Get code velocity statistics for a period."""
        with self.connection() as conn:
            cursor = conn.execute("""
                SELECT 
                    COUNT(*) as total_commits,
                    COUNT(DISTINCT author_id) as active_authors,
                    SUM(additions) as total_additions,
                    SUM(deletions) as total_deletions,
                    SUM(files_changed) as total_files_changed,
                    AVG(additions + deletions) as avg_changes_per_commit
                FROM commits
                WHERE authored_at >= datetime('now', ?)
            """, (f"-{days} days",))
            row = cursor.fetchone()
            return dict(row) if row else {}
    
    def get_summary(self) -> Dict[str, Any]:
        """Get overall repository summary."""
        with self.connection() as conn:
            cursor = conn.execute("""
                SELECT 
                    COUNT(*) as total_commits,
                    COUNT(DISTINCT author_id) as total_authors,
                    MIN(authored_at) as first_commit,
                    MAX(authored_at) as last_commit,
                    SUM(additions) as total_additions,
                    SUM(deletions) as total_deletions
                FROM commits
            """)
            return dict(cursor.fetchone())
