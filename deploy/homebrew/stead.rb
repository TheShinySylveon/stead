class Stead < Formula
  include Language::Python::Virtualenv

  desc "Local-first context system and autonomous factories over plain Markdown + Git"
  homepage "https://github.com/TheShinySylveon/stead"
  url "https://github.com/TheShinySylveon/stead/archive/refs/tags/v0.1.1.tar.gz"
  sha256 "af4e5a20c2a2196bf98cad164bb24a912578d627f173fd03129fe71bdb94a1d3"
  license "Apache-2.0"
  head "https://github.com/TheShinySylveon/stead.git", branch: "main"

  depends_on "python@3.12"

  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match "0.1.1", shell_output("#{bin}/stead version")
    system bin/"stead", "--root", testpath/"ws", "init"
    system bin/"stead", "--root", testpath/"ws", "doctor"
  end
end
