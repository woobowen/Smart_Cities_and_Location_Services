# 本次环境与配置登记

- 使用现有项目`.venv`（CPython3.12.3及task2 requirements）和现有Linux XeLaTeX/latexmk/Poppler/LibreOffice/Noto CJK/DejaVu。
- 新增系统包：0。新增pip/npm/cargo包：0。新增工具链/字体：0。未修改.bashrc、PATH、全局字体或系统配置。
- 本地Git配置文件`.git/info/exclude`增加唯一规则`/task2/results/teacher_submission_20261113/private/`，保护新增逐单trace/时间窗/EA genes，不加入公开Git。这是本任务的配置改动；应保留以维护已批准公开边界。
- 首次探查PyMuPDF导入不存在，未安装；后续使用现有Poppler渲染、pdftotext和Pillow作PDF验证，不影响指定200dpi实际逐页查看。
- 独立临时解包目录用于实际测试；公开作者下载及其CSV仅留本地临时目录，不进入ZIP/Git。受保护规范原始数据和历史结果未删除。
- Notebook独立解包使用已安装的project kernel解释器，但代码import被断言解析到新解压目录；不是重新建全局环境或改装系统Python。
