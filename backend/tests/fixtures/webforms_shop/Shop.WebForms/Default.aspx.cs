using System;
using System.Web.UI;

namespace Shop.WebForms
{
    public partial class _Default : Page
    {
        protected void Page_Load(object sender, EventArgs e)
        {
            lblToday.Text = DateTime.Today.ToString("D");
        }
    }
}
