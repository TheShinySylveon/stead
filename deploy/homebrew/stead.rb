class Stead < Formula
  include Language::Python::Virtualenv

  desc "Local-first context system and autonomous factories over plain Markdown + Git"
  homepage "https://github.com/TheShinySylveon/stead"
  url "https://github.com/TheShinySylveon/stead/archive/refs/tags/v0.5.0.tar.gz"
  sha256 "c8eb0c7920a2e73bf0af36c16785dc9f0430e2b6edf7fe85f52a716eb39f1075"
  license "Apache-2.0"
  head "https://github.com/TheShinySylveon/stead.git", branch: "main"

  depends_on "python@3.12"

  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match "0.5.0", shell_output("#{bin}/stead version")
    system bin/"stead", "--root", testpath/"ws", "init"
    system bin/"stead", "--root", testpath/"ws", "doctor"
  end
end
