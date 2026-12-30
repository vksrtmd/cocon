"""cocon/workflow-split.sh, the session's workflow-split: real git repos with a local bare origin. GitHub's refusal of
a push that holds workflow edits isn't modelled; the tests assert that no commit left to push holds one."""
import unittest

from harness import KitCase

CI = ".github/workflows/ci.yml"


class WorkflowSplit(KitCase):
    def setUp(self):
        super().setUp()
        self.origin = self.tmp / "origin.git"
        self.repo = self.new_repo("web")
        self.git(self.repo, "init", "-q", "--bare", self.origin)
        self.git(self.repo, "branch", "-M", "main")
        self.commit("base", {CI: "v1\n", "app": "1\n"})
        self.git(self.repo, "remote", "add", "origin", self.origin)
        self.git(self.repo, "push", "-q", "origin", "main")
        self.git(self.repo, "switch", "-q", "-c", "feat")
        self.patch = self.repo / ".git/feat-workflows.patch"

    def commit(self, subject, files):
        """Commit files (path -> text, or None to delete) in the repo; its SHA."""
        for path, text in files.items():
            f = self.repo / path
            f.parent.mkdir(parents=True, exist_ok=True)
            if text is None:
                f.unlink()
            else:
                f.write_text(text)
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "--allow-empty", "-m", subject)
        return self.rev("HEAD")

    def rev(self, name):
        return self.git(self.repo, "rev-parse", name, out=True).strip()

    def show(self, spec):
        return self.git(self.repo, "show", spec, out=True)

    def subjects(self, revs="origin/main..feat"):
        return self.git(self.repo, "log", "--format=%s", "--reverse", revs, out=True).split("\n")[:-1]

    def status(self):
        return self.git(self.repo, "status", "--porcelain", out=True)

    def split(self, *args, rc=0, cwd=None):
        r = self.run_kit("workflow-split.sh", *(args or ["feat"]), cwd=cwd or self.repo)
        self.assertEqual(r.rc, rc, r.out + r.err)
        return r

    def refused(self, *args, why):
        """The split is refused with why, and the branch, its checkout and the patch stay as they are."""
        before = (self.rev("feat"), self.status(), self.patch.exists() and self.patch.read_text())
        self.assertIn(why, self.split(*args, rc=1).err)
        self.assertEqual((self.rev("feat"), self.status(), self.patch.exists() and self.patch.read_text()), before)

    def assert_restores(self, tree):
        """The branch plus the patch is tree, applied as workflow-push does."""
        self.git(self.repo, "apply", "--index", self.patch)
        self.assertEqual(self.git(self.repo, "write-tree", out=True).strip(), tree)

    def test_workflow_edits_move_from_the_commits_to_the_patch(self):
        self.commit("app 2", {"app": "2\n"})
        self.commit("mixed", {"app": "3\n", CI: "v2\n", ".github/workflows/new.yml": "n\n"})
        self.commit("app 4", {"app": "4\n"})
        tree = self.rev("feat^{tree}")
        self.split()
        self.assertEqual(self.subjects(), ["app 2", "mixed", "app 4"])
        self.assertEqual(self.git(self.repo, "log", "--format=%H", "origin/main..feat", "--", ".github", out=True), "")
        self.assertEqual(self.show("feat~1:app"), "3\n")
        self.assertEqual(self.status(), "")
        self.assertEqual((self.repo / CI).read_text(), "v1\n")
        self.assertEqual(self.patch.read_text().split("\n")[0], "mixed")
        self.assert_restores(tree)

    def test_leaves_no_ref_behind(self):
        self.commit("ci", {CI: "v2\n"})
        refs = self.git(self.repo, "for-each-ref", "--format=%(refname)", out=True)
        self.split()
        self.assertEqual(self.git(self.repo, "for-each-ref", "--format=%(refname)", out=True), refs)

    def test_a_commit_of_workflow_edits_alone_is_dropped_and_an_empty_one_kept(self):
        self.commit("ci", {CI: "v2\n"})
        self.commit("retrigger", {})
        self.split()
        self.assertEqual(self.subjects(), ["retrigger"])

    def test_commits_before_the_first_workflow_edit_keep_their_sha(self):
        first = self.commit("app 2", {"app": "2\n"})
        self.commit("ci", {CI: "v2\n"})
        self.split()
        self.assertEqual(self.rev("feat"), first)

    def test_a_rewritten_commit_keeps_its_author_date_and_message(self):
        (self.repo / CI).write_text("v2\n")
        (self.repo / "app").write_text("2\n")
        self.git(self.repo, "commit", "-qa", "--author", "Ann <ann@x>", "--date", "2020-01-02T03:04:05+0200",
                 "-m", "title", "-m", "# body\n\nTrailer: x")
        fmt = "--format=%an|%ae|%aI|%B"
        before = self.git(self.repo, "log", "-1", fmt, "feat", out=True)
        self.split()
        self.assertEqual(self.git(self.repo, "log", "-1", fmt, "feat", out=True), before)
        self.assertIn("2020-01-02T03:04:05+02:00", before)

    def test_deleted_workflow_is_put_back_and_deleted_by_the_patch(self):
        self.commit("drop ci", {CI: None})
        tree = self.rev("feat^{tree}")
        self.split()
        self.assertEqual((self.repo / CI).read_text(), "v1\n")
        self.assert_restores(tree)

    def test_a_merge_of_main_brings_main_s_workflows(self):
        self.commit("ci", {CI: "v1\n", ".github/workflows/new.yml": "n\n"})
        self.git(self.repo, "switch", "-q", "main")
        self.commit("main ci", {CI: "main\n"})
        self.git(self.repo, "push", "-q", "origin", "main")
        self.git(self.repo, "switch", "-q", "feat")
        self.git(self.repo, "merge", "-q", "--no-edit", "main")
        tree = self.rev("feat^{tree}")
        self.split()
        self.assertEqual(self.rev("feat:.github/workflows"), self.rev("origin/main:.github/workflows"))
        self.assertEqual(self.rev("feat^2"), self.rev("origin/main"))
        self.assert_restores(tree)

    def test_a_workflow_commit_already_on_origin_stays(self):
        # as workflow-push leaves it: on origin, the session's remote-tracking ref not yet fetched
        pushed = self.commit("ci", {CI: "v2\n"})
        self.git(self.repo, "push", "-q", self.origin, "feat")
        self.commit("ci again", {CI: "v3\n"})
        self.split()
        self.assertEqual(self.rev("feat"), pushed)
        self.assertIn("\n-v2\n+v3\n", self.patch.read_text())

    def test_splits_the_worktree_that_has_the_branch(self):
        self.commit("ci", {CI: "v2\n"})
        self.git(self.repo, "switch", "-q", "main")
        wt = self.tmp / "wt"
        self.git(self.repo, "worktree", "add", "-q", wt, "feat")
        self.split(cwd=self.repo / ".github")
        self.assertEqual((wt / CI).read_text(), "v1\n")
        self.assertEqual(self.git(wt, "status", "--porcelain", out=True), "")
        self.assertTrue(self.patch.exists())

    def test_uncommitted_work_outside_the_workflows_is_kept(self):
        self.commit("ci", {CI: "v2\n"})
        (self.repo / "app").write_text("wip\n")
        self.split()
        self.assertEqual(self.status(), " M app\n")

    def test_an_uncommitted_workflow_edit_is_refused(self):
        self.commit("ci", {CI: "v2\n"})
        (self.repo / CI).write_text("wip\n")
        self.refused("feat", why="uncommitted")
        self.assertEqual((self.repo / CI).read_text(), "wip\n")

    def test_several_workflow_commits_need_a_subject(self):
        self.commit("ci 2", {CI: "v2\n"})
        self.commit("ci 3", {CI: "v3\n"})
        self.refused("feat", why="ci 3")
        self.split("feat", "Bump ci")
        self.assertEqual(self.patch.read_text().split("\n")[0], "Bump ci")

    def test_a_patch_not_yet_pushed_is_not_overwritten(self):
        self.commit("ci", {CI: "v2\n"})
        self.split()
        self.commit("more", {".github/workflows/new.yml": "n\n"})
        self.refused("feat", why="not on feat")

    def test_a_patch_the_branch_already_has_is_replaced(self):
        self.commit("ci", {CI: "v2\n"})
        self.split()
        self.git(self.repo, "apply", "--index", self.patch)
        self.git(self.repo, "commit", "-qm", "ci")
        self.git(self.repo, "push", "-q", "origin", "feat")
        self.commit("more", {".github/workflows/new.yml": "n\n"})
        self.split()
        self.assertEqual(self.patch.read_text().split("\n")[0], "more")

    def test_an_executable_workflow_which_workflow_push_refuses_is_refused(self):
        self.commit("ci", {".github/workflows/x.sh": "x\n"})
        (self.repo / ".github/workflows/x.sh").chmod(0o755)
        self.git(self.repo, "commit", "-qa", "--amend", "-m", "ci")
        self.refused("feat", why="mode 100755")

    def test_an_edit_undone_later_leaves_no_patch(self):
        self.commit("ci", {CI: "v2\n"})
        self.commit("app 2", {"app": "2\n"})
        self.commit("undo ci", {CI: "v1\n"})
        self.split()
        self.assertEqual(self.subjects(), ["app 2"])
        self.assertFalse(self.patch.exists())

    def test_a_branch_without_workflow_edits_is_left_alone(self):
        tip = self.commit("app 2", {"app": "2\n"})
        self.assertIn("nothing to split", self.split().out)
        self.assertEqual(self.rev("feat"), tip)
        self.assertFalse(self.patch.exists())

    def test_a_branch_name_with_a_slash(self):
        self.git(self.repo, "branch", "-m", "fix/ci")
        self.commit("ci", {CI: "v2\n"})
        self.split("fix/ci")
        self.assertTrue((self.repo / ".git/fix/ci-workflows.patch").exists())

    def test_bad_arguments_are_refused(self):
        self.assertIn("usage:", self.split("feat", "a", "b", rc=1).err)
        self.assertIn("no branch nope", self.split("nope", rc=1).err)


if __name__ == "__main__":
    unittest.main()
