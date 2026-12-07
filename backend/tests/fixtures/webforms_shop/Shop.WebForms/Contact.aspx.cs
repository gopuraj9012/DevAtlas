using System;
using System.Web.UI;
using Shop.WebForms.Services;

namespace Shop.WebForms
{
    public partial class Contact : Page
    {
        protected void Page_Load(object sender, EventArgs e)
        {
            if (!IsPostBack)
            {
                txtName.Text = Session["UserName"] as string ?? "";
                ViewState["Attempts"] = 0;
            }
        }

        protected void btnSend_Click(object sender, EventArgs e)
        {
            if (!Page.IsValid)
            {
                return;
            }
            ViewState["Attempts"] = (int)ViewState["Attempts"] + 1;
            new ContactService().Send(txtName.Text, txtEmail.Text, ddlTopic.SelectedValue, txtMessage.Text, chkCopy.Checked);
            litName.Text = Server.HtmlEncode(txtName.Text);
            pnlForm.Visible = false;
            phThanks.Visible = true;
            Application["Messages"] = (int)(Application["Messages"] ?? 0) + 1;
        }

        protected void lnkClear_Click(object sender, EventArgs e)
        {
            txtName.Text = "";
            txtEmail.Text = "";
            txtMessage.Text = "";
            Response.Redirect("~/Contact.aspx");
        }
    }
}
