#!/usr/bin/env bash
# workflow-split: in a session, move a branch's committed .github/workflows/ edits into the patch workflow-push takes.
#
#   workflow-split BRANCH [SUBJECT]
#
# Rebuilds BRANCH's commits that aren't on origin without their workflow edits (one left empty is dropped; those before
# the first edit keep their SHA), and writes the edits to BRANCH-workflows.patch in the git common dir, under SUBJECT
# (default: the subject of the one commit that has them). Before it moves BRANCH, and the checkout that has it, it
# checks that the new tip plus the patch is the old tree. It fetches origin first and pushes nothing.
# Exit: 0 split, or nothing to split; otherwise BRANCH is unchanged. Undo: the old tip it prints, also in the reflog.
# In bash because the image has no Python without --with python (ADR 0013); 3.2, because the tests run on macOS.
set -euo pipefail

die() { echo "workflow-split: $*" >&2; exit 1; }
wf=.github/workflows

if [[ $# != [12] || -z $1 ]]; then die "usage: workflow-split BRANCH [SUBJECT]"; fi
name=$1 subject=${2-}
[[ $subject != *$'\n'* ]] || die "SUBJECT must be one line"
top=$(git rev-parse --show-toplevel) || die "not in a git checkout"
cd "$top"
old=$(git rev-parse -q --verify "refs/heads/$name^{commit}") || die "no branch $name"
common=$(git rev-parse --path-format=absolute --git-common-dir)
patch=$common/$name-workflows.patch
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/new"  # new/<old SHA> holds the SHA of the commit that replaces it

# The workflows tree of commit $1; nothing when it has none.
workflows() { git rev-parse -q --verify "$1:$wf" || true; }
tmp_git() { GIT_INDEX_FILE=$tmp/index git "$@"; }

# workflow-push may have pushed a workflow commit since the last fetch: it's on origin, so it stays.
git fetch -q origin || die "cannot fetch origin"
git rev-list --reverse --topo-order --parents "$old" --not --remotes=origin > "$tmp/commits"

new=$old
: > "$tmp/edits"
while read -r -a line; do
  c=${line[0]} parents=("${line[@]:1}") args=() first="" second="" moved=""
  was=$(workflows "$c")
  for p in ${parents[@]+"${parents[@]}"}; do
    q=$p
    [[ ! -f $tmp/new/$p ]] || q=$(< "$tmp/new/$p")
    [[ $q == "$p" ]] || moved=1
    args+=(-p "$q")
    if [[ -z $first ]]; then first=$q; else second=$q; fi
  done
  before=""
  [[ -z $first ]] || before=$(workflows "${parents[0]}")
  # A merge isn't counted: its workflows differ from a parent's whenever the other side changed them.
  if [[ -z $second && $was != "$before" ]]; then git show -s --no-show-signature --format=%s "$c" >> "$tmp/edits"; fi

  # The workflows the commit gets: its parent's, or for a merge those of the side that changed them.
  want=""
  [[ -z $first ]] || want=$(workflows "$first")
  if [[ -n $second ]]; then
    theirs=$(workflows "$second")
    base=$(git merge-base "$first" "$second") || die "merge $c joins unrelated histories: split it by hand"
    base=$(workflows "$base")
    if ((${#parents[@]} > 2)); then die "merge $c has more than two parents: split it by hand"
    elif [[ $want == "$base" ]]; then want=$theirs
    elif [[ $theirs != "$base" && $theirs != "$want" ]]; then
      die "both sides of merge $c have pushed workflow changes: split it by hand"
    fi
  fi

  oldtree=$(git rev-parse "$c^{tree}")
  tree=$oldtree
  if [[ $was != "$want" ]]; then
    tmp_git read-tree "$c"
    tmp_git rm -r -q -f --cached --ignore-unmatch -- "$wf"
    [[ -z $want ]] || tmp_git read-tree --prefix="$wf/" "$want"
    tree=$(tmp_git write-tree)
  fi
  firsttree="" parenttree=""
  if ((${#parents[@]} == 1)); then
    firsttree=$(git rev-parse "$first^{tree}")
    parenttree=$(git rev-parse "${parents[0]}^{tree}")
  fi
  if [[ $tree == "$oldtree" && -z $moved ]]; then new=$c
  elif [[ $tree == "$firsttree" && $oldtree != "$parenttree" ]]; then new=$first
  else
    an=$(git show -s --no-show-signature --format=%an "$c")
    ae=$(git show -s --no-show-signature --format=%ae "$c")
    ad=$(git show -s --no-show-signature --format=%ad --date=raw "$c")
    new=$(git cat-file commit "$c" | sed '1,/^$/d' |
      GIT_AUTHOR_NAME=$an GIT_AUTHOR_EMAIL=$ae GIT_AUTHOR_DATE="@$ad" git commit-tree "$tree" ${args[@]+"${args[@]}"} -F -)
  fi
  echo "$new" > "$tmp/new/$c"
done < "$tmp/commits"

[[ $new != "$old" ]] || { echo "workflow-split: nothing to split: $name has no unpushed workflow edits"; exit 0; }

# Plumbing, so no diff.* setting (renames, noprefix) shapes the patch.
git diff-tree -p --no-renames --no-ext-diff --no-textconv --binary --full-index "$new" "$old" -- "$wf" > "$tmp/diff"
tmp_git read-tree "$new"
if [[ -s $tmp/diff ]]; then
  if [[ -z $subject ]]; then
    edits=$(< "$tmp/edits")
    [[ -n $edits && $edits != *$'\n'* ]] || die "not one commit edits workflows, so pass the patch's SUBJECT. Theirs:"$'\n'"$edits"
    subject=$edits
  fi
  { printf '%s\n' "$subject"; cat "$tmp/diff"; } > "$tmp/patch"
  summary=$(git apply --summary "$tmp/patch")
  bad=$(grep -vE '^ (create|delete) mode 100644 ' <<< "$summary" | grep . || true)
  [[ -z $bad ]] || die "workflow-push takes only regular files, mode 100644:$bad"
  tmp_git apply --cached --whitespace=nowarn "$tmp/patch"
fi
got=$(tmp_git write-tree)
want=$(git rev-parse "$old^{tree}")
[[ $got == "$want" ]] || die "the split commits plus the patch don't give $name's tree: nothing changed"

# A patch already there is replaced only when the branch, here or on origin, has it.
if [[ -s $tmp/diff && ( -e $patch || -L $patch ) ]]; then
  has=""
  for ref in "$new" "refs/remotes/origin/$name"; do
    tmp_git read-tree "$ref" 2>/dev/null || continue
    if tmp_git apply --cached --reverse --check "$patch" 2>/dev/null; then has=1; fi
  done
  [[ -n $has ]] || die "$patch is not on $name yet and would be lost: commit it here (git apply --index), delete it, and rerun"
fi

# The checkout that has the branch follows it; read-tree refuses to lose uncommitted work, first in a dry run.
wt=$(git worktree list --porcelain | awk -v b="branch refs/heads/$name" '/^worktree /{w=substr($0, 10)} $0==b{print w}')
if [[ -n $wt ]]; then
  [[ -d $wt ]] || die "$name is checked out at $wt, which isn't mounted here"
  git -C "$wt" update-index -q --refresh > /dev/null || true
  git -C "$wt" read-tree -n -m -u "$old" "$new" || die "commit the uncommitted workflow edits in $wt first"
fi
if [[ -s $tmp/diff ]]; then
  mkdir -p "$(dirname "$patch")"
  cp "$tmp/patch" "$patch.tmp"
  mv -f "$patch.tmp" "$patch"
fi
[[ -z $wt ]] || git -C "$wt" read-tree -m -u "$old" "$new"
if ! git update-ref -m "workflow-split: from $old" "refs/heads/$name" "$new" "$old"; then
  [[ -z $wt ]] || git -C "$wt" read-tree -m -u "$new" "$old"
  die "$name moved meanwhile: rerun"
fi

echo "workflow-split: $name is now $new without its workflow edits (was $old)"
if [[ -s $tmp/diff ]]; then
  echo "patch: $patch ($subject)"
  echo "next: push $name, then the user runs on the host: workflow-push $name"
else
  echo "no patch: the edits cancel out"
fi
